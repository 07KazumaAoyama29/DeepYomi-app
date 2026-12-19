"""照合済みの読書記録を別フォルダに復元する。現在の保存先設定には触れない。"""
from contextlib import ExitStack
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import zipfile

from backup_archive import (_DATA, _INVALID, _MISMATCH, _archive_path, _check, _destination,
                            _digest, _inventory, _unique, _verified_archive)
from library_check import inspect_library
from storage import Store, _RESTORE_PREFIX, _SCHEMA, _checked, _child, _topics, _write_json


def _info(path, archive, manifest):
    marker = _DATA + "format.json"
    if archive.getinfo(marker).file_size > 4096:
        raise ValueError(_INVALID)
    try:
        data = json.loads(archive.read(marker).decode("utf-8"), object_pairs_hook=_unique)
        manifest["version"].encode("utf-8")
    except (ValueError, RecursionError) as exc:
        raise ValueError(_INVALID) from exc
    if not isinstance(data, dict) or data.get("schema") != _SCHEMA:
        raise ValueError("未対応の読書データ形式です。対応する版を確認してください。")
    _checked(data.get("id"))
    files = manifest["files"]
    size = sum(f["size"] for f in files.values())
    # 小さいファイルの割当と、セッションをリセットする際の一時ファイルの分も見込む。
    largest = max((f["size"] for name, f in files.items() if name.endswith("/topics.json")), default=0)
    required = size + largest + 4096 * (len(files) + len(manifest["directories"])) + 1024**2
    # 目録には全ファイルの名前・サイズ・SHA-256 が含まれ、復元時にも再照合する。
    token = hashlib.sha256(archive.read("manifest.json")).hexdigest()
    return dict(path=str(path), created=manifest["created"], version=manifest["version"],
                books=manifest["books"], files=len(files), bytes=size, required=required, token=token)


def preview_restore(path, progress, cancel):
    path = _archive_path(path)
    with _verified_archive(path, progress, cancel) as (archive, manifest):
        return _info(path, archive, manifest)


def _local(stage, name):
    # ZIP の項目は _verified_archive の許可リストで検査済み。
    # 作業中に親フォルダが外部へのリンクに変わった場合も書き込まない。
    path = stage / name
    if path.parent.resolve(strict=True) != path.parent:
        raise ValueError("復元先のフォルダが変更されました。")
    return _child(path.parent, path.name)


def _extract(stage, archive, manifest, total, progress, cancel):
    for name in manifest["directories"]:
        _check(cancel)
        _local(stage, name).mkdir()
    done = 0
    for name, expected in manifest["files"].items():
        _check(cancel)
        with archive.open(name) as src, _local(stage, name).open("xb") as out:
            actual = _digest(src, progress, cancel, "extract", done, total, out)
            if actual != expected:
                raise ValueError(_MISMATCH)
            out.flush()
            os.fsync(out.fileno())
        done += actual["size"]


def _check_copy(stage, manifest, total, progress, cancel):
    progress("recheck", 0, total)
    done = 0
    for name, expected in manifest["files"].items():
        _check(cancel)
        with _local(stage, name).open("rb") as src:
            if _digest(src, progress, cancel, "recheck", done, total) != expected:
                raise ValueError("展開後のファイルがバックアップと一致しません。復元を中止しました。")
        done += expected["size"]


def _fresh_sessions(stage, manifest, cancel):
    # ZIP と一致していることを確認した後、復元側だけで以前の CLI との紐付けを外す。
    for name in manifest["files"]:
        if not name.endswith("/topics.json"):
            continue
        _check(cancel)
        path = _local(stage, name)
        topics = _topics(path.parent)
        if all(t.get(k, False) is None for t in topics for k in ("session", "seen")):
            continue
        for topic in topics:
            topic.update(session=None, seen=None)
        _write_json(path, topics)
        if _topics(path.parent) != topics:
            raise ValueError("復元した対話を確認できませんでした。")


def _publish(stage, destination, stamp, longest, cancel):
    for i in range(1000):
        _check(cancel)
        suffix = f"-{i}" if i else ""
        parent = destination / f"DeepYomi-Restored-{stamp}{suffix}"
        _check_length(parent, longest)
        try:
            # POSIX の rename は空のフォルダを置き換えるため、親を新規作成して予約する。
            parent.mkdir(mode=0o700)
        except FileExistsError:
            continue
        try:
            _check(cancel)
            (stage / _DATA).rename(parent / _DATA)
        except BaseException:
            parent.rmdir()
            raise
        return parent
    raise ValueError("同名の復元先が多数あります。別のフォルダを選んでください。")


def _check_length(parent, longest):
    if os.name == "nt" and len(str(parent).encode("utf-16-le")) // 2 + 1 + longest > 259:
        raise ValueError("復元後のパスが長すぎます。ドライブ直下に近い短いフォルダを選んでください。")


def restore_backup(path, destination, token, progress, cancel):
    """プレビュー時の内容と一致する場合だけ、新しい親フォルダに復元する。"""
    path = _archive_path(path)
    dest = _destination(destination)
    with ExitStack() as stack:
        try:
            with _verified_archive(path, progress, cancel) as (archive, manifest):
                info = _info(path, archive, manifest)
                if token != info["token"]:
                    raise ValueError("選択した ZIP が変わりました。もう一度内容を確認してください。")
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                longest = max(len(name.encode("utf-16-le")) // 2 for name in manifest["files"])
                _check_length(dest / f"DeepYomi-Restored-{stamp}", longest)
                if shutil.disk_usage(dest).free < info["required"]:
                    raise ValueError("復元先の空き容量が不足しています。別のフォルダを選んでください。")
                _check(cancel)
                temp = stack.enter_context(tempfile.TemporaryDirectory(dir=dest, prefix=_RESTORE_PREFIX))
                stage = Path(temp)
                _extract(stage, archive, manifest, info["bytes"], progress, cancel)
                _check_copy(stage, manifest, info["bytes"], progress, cancel)
                _fresh_sessions(stage, manifest, cancel)
                identity, _ = Store._open(stage)
                entries = _inventory(stage, cancel)
                report = inspect_library(stage, checkpoint=lambda: _check(cancel), progress=progress)
                if report["issues"] or report["books"] != info["books"]:
                    raise ValueError("復元したデータの点検で問題が見つかりました。別のバックアップを確認してください。")
                if entries != _inventory(stage, cancel):
                    raise ValueError("点検中に復元先の内容が変わりました。復元を中止しました。")
        except (zipfile.BadZipFile, EOFError) as exc:
            raise ValueError(_MISMATCH) from exc
        parent = _publish(stage, dest, stamp, longest, cancel)
        return dict(parent=str(parent), identity=identity, report=report)
