"""読書用ファイルだけを収録し、照合に成功した ZIP だけを公開する。

呼び出し側で点検とアプリ内の書き込み停止を行う。照合は作成時の内容との
一致を調べるもので、作成者の証明やバックアップからの復元は行わない。
"""
from contextlib import ExitStack, contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import zipfile

from app_paths import app_version
from storage import Store, _BACKUP, _ID, _IMAGE, _RESERVED, _child, _location, _name_key


_FORMAT = "DeepYomiBackup/1"
_DATA = "DeepYomiData/"
_LIBRARY = _DATA + "library/"
_FILES = {"metadata.json", "topics.json", "output.md"}
_FOLDERS = {
    "memo-history": _ID + r"\.md",
    "attachments": _ID + r"\.(?:jpg|png|webp|md|txt|pdf(?:\.txt)?)",
    "covers": _ID + _IMAGE,
    "backups": _BACKUP + r"\.md|links-" + _ID + r"\.json",
}
_CHUNK = 1024 * 1024
_MAX_MANIFEST = 64 * _CHUNK
_CHANGED = "作成中に読書データが変わりました。ほかのアプリや同期を停止してから再試行してください。"
_MISMATCH = "作成時の記録と一致しません。別のバックアップを確認してください。"
_INVALID = "DeepYomi のバックアップ形式を確認できません。対応する ZIP ファイルを指定してください。"


class Cancelled(Exception):
    pass


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def _allowed(name):
    """コピー元と ZIP の両方に同じ規則を適用。末尾の / でディレクトリを表す。"""
    if name in {_DATA, _LIBRARY, _DATA + "format.json"}:
        return True
    if not name.startswith(_LIBRARY):
        return False
    title, slash, entry = name[len(_LIBRARY):].partition("/")
    if (not slash or not title or title != title.strip(" .")
            or re.search(r'[<>:"\\|?*\x00-\x1f\x7f]', title)
            or _RESERVED.fullmatch(title.split(".", 1)[0].rstrip())):
        return False
    if entry in {"", "reflection.json"} or entry in _FILES:
        return True
    folder, slash, file = entry.partition("/")
    return bool(slash and folder in _FOLDERS and (not file or re.fullmatch(_FOLDERS[folder], file)))


def _layout(names):
    """空フォルダも含め、親を欠く項目や別 OS で衝突する名前を認めない。"""
    if not {_DATA, _LIBRARY, _DATA + "format.json"}.issubset(names):
        raise ValueError(_MISMATCH)
    books = 0
    keys = set()
    for name in names:
        key = _name_key(name.removesuffix("/"))
        if key in keys or not _allowed(name):
            raise ValueError(_MISMATCH)
        keys.add(key)
        if name != _DATA and name.removesuffix("/").rpartition("/")[0] + "/" not in names:
            raise ValueError(_MISMATCH)
        if name.endswith("/") and name.count("/") == 3:
            books += 1
            if (not all(name + f in names for f in _FILES)
                    or not all(name + d + "/" in names for d in _FOLDERS)):
                raise ValueError(_MISMATCH)
    return books


def _stamp(info):
    # Windows の ctime は Python の版や stat / fstat により意味が異なる。
    return (info.st_size, info.st_mtime_ns, info.st_ino, info.st_dev,
            info.st_ctime_ns if os.name == "posix" else None)


def _inventory(parent, cancel=None, progress=None):
    _check(cancel)
    root = Store._open(parent)[1].parent
    entries = {_DATA: _stamp(root.stat())}

    def visit(folder):
        for child in sorted(folder.iterdir()):
            _check(cancel)
            path = _child(folder, child.name)
            info = path.stat(follow_symlinks=False)
            directory = stat.S_ISDIR(info.st_mode)
            if not directory and path.name.casefold() in {".ds_store", "desktop.ini", "thumbs.db"}:
                continue
            name = path.relative_to(parent).as_posix() + ("/" if directory else "")
            if not _allowed(name):
                raise ValueError("保存領域に DeepYomi の管理対象外の項目があります。保存先を確認してください。")
            entries[name] = _stamp(info)
            if progress:
                progress("prepare", len(entries), 0)
            if directory:
                visit(path)
    visit(root)
    return entries


def _space(parent, destination, entries):
    size = sum(stamp[0] for name, stamp in entries.items() if not name.endswith("/"))
    # ZIP_STORED に固定。名前はローカルヘッダ・中央ディレクトリ・目録の3か所に入る。
    overhead = sum(3 * len(name.encode()) + 320 for name in entries)
    return dict(bytes=size, required=size + overhead + _CHUNK, free=shutil.disk_usage(destination).free,
                sameDrive=parent.stat().st_dev == destination.stat().st_dev)


def _destination(value):
    dest = _location(str(value))
    if any(p.name.casefold() == "deepyomi.app" for p in (dest, *dest.parents)):
        raise ValueError("アプリ本体の外にあるフォルダを選んでください。")
    return dest


def estimate(parent, destination, progress=None, cancel=None):
    parent, dest = _location(str(parent)), _destination(destination)
    entries = _inventory(parent, cancel, progress)
    # Creation runs a full inspection and reports the specific missing files.
    return _space(parent, dest, entries)


def _digest(stream, progress, cancel, stage, done, total, output=None):
    digest = hashlib.sha256()
    length = 0
    while True:
        _check(cancel)
        block = stream.read(_CHUNK)
        if not block:
            break
        if output:
            output.write(block)
        digest.update(block)
        length += len(block)
        progress(stage, done + length, total)
    return dict(size=length, sha256=digest.hexdigest())


def _write(stream, parent, entries, manifest, total, progress, cancel):
    done = 0
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, stamp in entries.items():
            _check(cancel)
            if name.endswith("/"):
                archive.mkdir(name)
                continue
            path = parent / name
            if path.resolve(strict=True) != path:
                raise ValueError(_CHANGED)
            with _child(path.parent, path.name).open("rb") as source:
                if _stamp(os.fstat(source.fileno())) != stamp:
                    raise ValueError(_CHANGED)
                with archive.open(name, "w", force_zip64=stamp[0] >= zipfile.ZIP64_LIMIT) as out:
                    item = _digest(source, progress, cancel, "copy", done, total, out)
                if item["size"] != stamp[0] or _stamp(os.fstat(source.fileno())) != stamp:
                    raise ValueError(_CHANGED)
                done += item["size"]
                manifest["files"][name] = item
        raw = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > _MAX_MANIFEST:
            raise ValueError("ファイル数が多いため ZIP を作成できません。保存先全体を手動でコピーしてください。")
        archive.writestr("manifest.json", raw)
    stream.flush()
    os.fsync(stream.fileno())


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError(_INVALID)
    return values


def _verify(archive, progress, cancel):
    files, directories = {}, set()
    for item in archive.infolist():
        _check(cancel)
        name = item.filename
        mode = stat.S_IFMT(item.external_attr >> 16)
        if (name != item.orig_filename or name in files or name in directories
                or item.compress_type != zipfile.ZIP_STORED or item.compress_size != item.file_size
                or item.flag_bits & 1 or mode not in (0, stat.S_IFDIR if item.is_dir() else stat.S_IFREG)):
            raise ValueError(_INVALID)
        if item.is_dir():
            if item.file_size or archive.read(item):
                raise ValueError(_INVALID)
            directories.add(name)
        else:
            files[name] = item
    marker = files.pop("manifest.json", None)
    if marker is None or marker.file_size > _MAX_MANIFEST:
        raise ValueError(_INVALID)
    books = _layout(files.keys() | directories)
    data = json.loads(archive.read(marker).decode("utf-8"), object_pairs_hook=_unique)
    if (not isinstance(data, dict) or data.get("schema") != _FORMAT
            or not isinstance(data.get("version"), str) or not data["version"]
            or not isinstance(data.get("created"), str)
            or datetime.fromisoformat(data["created"]).tzinfo is None
            or not isinstance(data.get("files"), dict) or not isinstance(data.get("directories"), list)):
        raise ValueError(_INVALID)
    if (type(data.get("books")) is not int or data["books"] != books
            or data["files"].keys() != files.keys() or data["directories"] != sorted(directories)):
        raise ValueError(_MISMATCH)
    total = sum(item.file_size for item in files.values())
    done = 0
    for name, item in files.items():
        with archive.open(item) as src:
            actual = _digest(src, progress, cancel, "verify", done, total)
        expected = data["files"][name]
        if actual != expected or type(expected["size"]) is not int:
            raise ValueError(_MISMATCH)
        done += actual["size"]
    _check(cancel)
    return data


@contextmanager
def _verified_archive(path, progress, cancel):
    """照合した ZIP を開いたまま使い、処理後にも差し替えがないことを確かめる。"""
    _check(cancel)
    before = _stamp(path.stat(follow_symlinks=False))
    with ExitStack() as stack:
        try:
            archive = stack.enter_context(zipfile.ZipFile(path, "r"))
            data = _verify(archive, progress, cancel)
        except (ValueError, zipfile.BadZipFile, NotImplementedError, RecursionError, OverflowError, EOFError) as exc:
            raise ValueError(_MISMATCH if str(exc) == _MISMATCH or isinstance(exc, zipfile.BadZipFile)
                             else _INVALID) from exc
        if before != _stamp(path.stat(follow_symlinks=False)):
            raise ValueError(_MISMATCH)
        yield archive, data
    if before != _stamp(path.stat(follow_symlinks=False)):
        raise ValueError(_MISMATCH)


def _verify_path(path, progress, cancel, expected=None):
    with _verified_archive(path, progress, cancel) as (_, data):
        if expected is not None and data != expected:
            raise ValueError(_MISMATCH)
    return dict(path=str(path), created=data["created"], books=data["books"],
                files=len(data["files"]), bytes=path.stat().st_size)


def _archive_path(path):
    path = Path(path)
    if not path.is_absolute() or path.drive.startswith("\\\\") or path.suffix.lower() != ".zip":
        raise ValueError("端末内の ZIP ファイルを絶対パスで指定してください。")
    path = _child(path.parent.resolve(strict=True), path.name)
    if not path.is_file() or path.drive.startswith("\\\\"):
        raise ValueError("ZIP ファイルが見つかりません。")
    return path


def verify_backup(path, progress, cancel):
    return _verify_path(_archive_path(path), progress, cancel)


def _publish(tmp, stamp):
    # os.replace は使用しない。同時に同名のファイルが作られても上書きしない。
    for i in range(1000):
        suffix = f"-{i}" if i else ""
        final = tmp.with_name(f"DeepYomi-{stamp}{suffix}.zip")
        try:
            if os.name == "nt":
                tmp.rename(final)
            else:
                try:
                    os.link(tmp, final)
                except (PermissionError, NotImplementedError) as exc:
                    raise ValueError("ZIP を上書きせずに確定できません。別の保存先を選んでください。") from exc
            return final
        except FileExistsError:
            continue
    raise ValueError("同名の ZIP が多数あります。別の保存先を選んでください。")


def create_backup(parent, destination, progress, cancel, *, preflight=None):
    """点検を行う場合、preflight() は問題があれば例外を送出する。"""
    parent, dest = _location(str(parent)), _destination(destination)
    entries = _inventory(parent, cancel, progress)
    if preflight is not None:
        # 点検中の変更も、コピー時と最終照合後の再走査で検出する。
        preflight()
        _check(cancel)
    space = _space(parent, dest, entries)
    if space["required"] > space["free"]:
        raise ValueError("バックアップ先の空き容量が不足しています。別の保存先を選んでください。")
    now = datetime.now().astimezone()
    version = app_version()
    if not version:
        raise ValueError("アプリの VERSION が読み取れません。配布ファイル全体を展開し直してください。")
    manifest = dict(schema=_FORMAT, version=version,
                    created=now.isoformat(), books=_layout(entries), files={},
                    directories=sorted(n for n in entries if n.endswith("/")))
    _check(cancel)
    stream = tempfile.NamedTemporaryFile(dir=dest, prefix=".DeepYomi-", suffix=".partial", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            _write(stream, parent, entries, manifest, space["bytes"], progress, cancel)
        result = _verify_path(tmp, progress, cancel, manifest)
        if entries != _inventory(parent, cancel):
            raise ValueError(_CHANGED)
        _check(cancel)
        result["path"] = str(_publish(tmp, now.strftime("%Y%m%d-%H%M%S")))
        return result
    finally:
        tmp.unlink(missing_ok=True)
