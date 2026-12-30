"""ReadingLab の永続化。呼び出し側のロック内で読み書きする。

資料編集では不変のメモ版・添付を先に書き、metadata.json の置換で公開する。
議題と会話は一緒に置換する。考察は独立して output.md だけを正本にする。
"""

import base64
import hashlib
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import re
import stat
import sys
import tempfile
import unicodedata
import uuid

from PIL import Image
from pypdf import PdfReader


def _sources(items, urls):
    if not isinstance(items, list) or len(items) > 10:
        raise ValueError("URL本文は10件まで保存できます。")
    if not items:
        return []
    from url_source import validate_source
    sources = [validate_source(item) for item in items]
    registered = {s.strip() for s in urls.splitlines()}
    keys = {s["url"] for s in sources}
    if len(keys) != len(items) or not keys <= registered:
        raise ValueError("取得した本文と登録URLの対応を確認してください。")
    if sum(len(s["text"]) for s in sources) > 1_000_000:
        raise ValueError("URL本文は合計100万文字以内にしてください。")
    return sources


_APP = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1])
_SCHEMA = "ReadingLab/1"
_RESTORE_PREFIX = ".DeepYomi-restore-"
_ID = r"[0-9a-f]{32}"
_IMAGE = r"\.(?:png|jpg|webp)"
_ATTACHMENT = _ID + r"\.(?:png|jpg|webp|txt|md|pdf)"
_BACKUP = r"[0-9]{1,20}-" + _ID
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])", re.I)
_REPLACE = str.maketrans('<>:"/\\|?*', '＜＞：＂／＼｜？＊')


def _name_key(name):
    # Disambiguate even on case-sensitive disks, for libraries copied between OSes.
    return unicodedata.normalize("NFC", name).casefold()


def _same_folder(source, target):
    # A case-only or NFC/NFD change can refer to one directory on macOS.
    return (source is not None and source.parent == target.parent
            and _name_key(source.name) == _name_key(target.name)
            and not target.is_symlink() and not target.is_junction()
            and source.samefile(target))


def _title_path(library, title, book_id, current=None, taken=None):
    """表示タイトルと内部IDを変えず、各OSで扱える単一パス要素にする。"""
    plain = unicodedata.normalize("NFC", title).translate(_REPLACE)
    plain = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", "_", plain).strip(" .") or "無題"
    # 80 UTF-16 units also fit within a 255-byte UTF-8 path component.
    limit = 80
    if os.name == "nt":
        # バックアップの相対パス等に66単位を確保。深い場所でも旧ID名と同じ32単位は使える。
        limit = max(32, min(limit, 259 - len(str(library).encode("utf-16-le")) // 2 - 66))
    if taken is None:
        taken = {_name_key(p.name) for p in library.iterdir() if current is None or p.name != current.name}
    for index in range(len(taken) + 2):
        extra = "" if index < 2 else f"-{index}"
        suffix = f" [{book_id[:8]}{extra}]" if index else ""
        size = 2 * (limit - len(suffix))
        stem = plain.encode("utf-16-le")[:size].decode("utf-16-le", "ignore").rstrip(" .")
        if _RESERVED.fullmatch(stem.split(".", 1)[0].rstrip()) or re.fullmatch(_ID, stem, re.I):
            stem = "_" + stem[:-1] if len(stem.encode("utf-16-le")) == size else "_" + stem
        name = (stem.rstrip(" .") or "無題") + suffix
        if _name_key(name) not in taken:
            path = library / name
            # 8.3形式の短い別名等も上書きしない。
            if not os.path.lexists(path) or _same_folder(current, path):
                return path
    raise ValueError("資料フォルダ名が重複しています。タイトルを変更してください。")


def _rename(source, target):
    if source.parent != target.parent and source.parent.parent != target.parent:
        raise ValueError("資料フォルダの指定が正しくありません。")
    if os.path.lexists(target) and not _same_folder(source, target):
        raise ValueError("既存のファイルやフォルダを上書きできません。")
    source.rename(target)


def _checked(value, pattern=_ID):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("管理用の識別子が正しくありません。")
    return value


def _child(parent, name):
    # 呼び出し元で固定名または検査済みの ID に限定する。
    path = parent / name
    if path.is_symlink() or path.is_junction():
        raise ValueError("外部へのリンクを含む保存先は使用できません。")
    try:
        info = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return path
    if stat.S_ISREG(info.st_mode):
        if info.st_nlink > 1:
            raise ValueError("外部へのリンクを含む保存先は使用できません。")
    elif not stat.S_ISDIR(info.st_mode):
        # In particular, do not block a request indefinitely reading a POSIX FIFO.
        raise ValueError("通常のファイルまたはフォルダを指定してください。")
    return path


def _atomic(path, data, *, before_replace=None):
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_json(path, value):
    _atomic(path, json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))


def _load_json(path):
    try:
        return json.loads(path.read_bytes())
    except ValueError as exc:
        raise ValueError("保存データの形式が正しくありません。保存先を確認してください。") from exc


def _damaged(folder, reason, meta=None):
    # 壊れたデータの ID は操作対象として使わない。表示用タイトルのみ救出する。
    title = meta.get("title") if isinstance(meta, dict) else None
    if not isinstance(title, str) or not title.strip() or re.search(r"[\ud800-\udfff]", title):
        title = folder.name if not re.fullmatch(_ID, folder.name) else "タイトル不明"
    return dict(id="", folderName=folder.name, title=title, author="", legacyFolder=False,
                cover=False, count=0, active=0, created="", reflection=None,
                loadError=f"「{folder.name}」の{reason} この資料は変更せず、同期状態やバックアップを確認してください。")


def _check_files(files):
    if not isinstance(files, list):
        raise ValueError("添付一覧が正しくありません。")
    for item in files:
        if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
                or not isinstance(item.get("warning", ""), str)):
            raise ValueError("添付情報が正しくありません。")
        _checked(item.get("id"), _ATTACHMENT)


def _topics(folder):
    try:
        topics = _load_json(_child(folder, "topics.json"))
        if not isinstance(topics, list):
            raise ValueError
        seen = set()
        for t in topics:
            if (not isinstance(t, dict) or not isinstance(t.get("id"), str) or not t["id"]
                    or t["id"] in seen or not isinstance(t.get("title"), str) or not t["title"].strip()
                    or not isinstance(t.get("state"), str) or not isinstance(t.get("hidden"), bool)
                    or not isinstance(t.get("busy"), bool) or not isinstance(t.get("messages"), list)
                    or (t["busy"] and not t["messages"])):
                raise ValueError
            seen.add(t["id"])
            for message in t["messages"]:
                if (not isinstance(message, dict) or message.get("role") not in ("user", "assistant")
                        or not isinstance(message.get("text"), str) or not isinstance(message.get("status"), str)):
                    raise ValueError
                _check_files(message.get("files", []))
        json.dumps(topics, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return topics
    except (ValueError, OSError, RecursionError) as exc:
        raise ValueError(f"「{folder.name}」の topics.json を読み込めません。資料を保護するため操作を中止しました。") from exc


def _location(value):
    if not isinstance(value, str):
        raise ValueError("保存先のフォルダを指定してください。")
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        raise ValueError("端末内の既存フォルダを絶対パスで指定してください。")
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("保存先が見つかりません。既存のフォルダを指定してください。") from exc
    if not path.is_dir() or path.drive.startswith("\\\\") or path.is_relative_to(_APP):
        raise ValueError("アプリ本体の外にあるローカルフォルダを選んでください。")
    if sys.platform == "darwin" and len(path.parts) >= len(_APP.parts):
        # Path equality is case-sensitive on POSIX even on a case-insensitive APFS volume.
        if Path(*path.parts[:len(_APP.parts)]).samefile(_APP):
            raise ValueError("アプリ本体の外にあるローカルフォルダを選んでください。")
    if any(p.name.casefold() in {"readinglabdata", "deepyomidata"} for p in (path, *path.parents)):
        raise ValueError("読書データの外にある親フォルダを指定してください。")
    return path


def _pdf_text(data):
    """画像のみ・抽出失敗のページも、範囲が分かるよう残す。"""
    try:
        pdf = PdfReader(io.BytesIO(data))
        if pdf.is_encrypted:
            return "", "暗号化されたPDFです。"
        chunks, missing = [], []
        for number, page in enumerate(pdf.pages, 1):
            try:
                text = page.extract_text().strip()
            except Exception:  # 不正な PDF ではページ単位で例外の種類が異なる
                text = ""
            if text:
                chunks.append(f"[p.{number}]\n{text}")
            else:
                missing.append(str(number))
        if not chunks:
            return "", "抽出できるテキストがありません。画像のOCRには対応していません。"
        warning = f"抽出できなかったページ：{', '.join(missing)}。" if missing else ""
        return "\n\n".join(chunks), warning
    except Exception:
        return "", "PDFの構造を読み取れません。破損や形式を確認してください。"


def _upload(folder, file, *, cover=False):
    if (not isinstance(file, dict) or not isinstance(file.get("name"), str)
            or not isinstance(file.get("data"), str)):
        raise ValueError("添付の形式が正しくありません。")
    name = file["name"].strip()
    if not name or len(name) > 255 or any(ord(c) < 32 or c in r"\/" for c in name):
        raise ValueError("ファイル名が正しくありません。")
    try:
        data = base64.b64decode(file["data"], validate=True)
    except ValueError as exc:
        raise ValueError("添付を読み取れません。ファイルを選び直してください。") from exc

    suffix = Path(name).suffix.lower()
    warning, extracted = "", None
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        try:
            with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
                suffix = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[image.format]
                image.load()
        except (OSError, Image.DecompressionBombError, ValueError, SyntaxError) as exc:
            raise ValueError("画像を開けません。PNG・JPEG・WebPを選んでください。") from exc
    elif cover:
        raise ValueError("表紙はPNG・JPEG・WebPから選んでください。")
    elif suffix == ".pdf":
        extracted, warning = _pdf_text(data)
    elif suffix in {".txt", ".md"}:
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError:
            warning = "UTF-8でないため読み取れません。"
    else:
        raise ValueError("添付はPDF・PNG・JPEG・WebP・Markdown・テキストに対応しています。")
    if warning:
        warning += "読書メモだけでも続行できます。"
    file_id = uuid.uuid4().hex + suffix
    _atomic(folder / file_id, data)
    if extracted is not None:
        _atomic(folder / (file_id + ".txt"), extracted.encode("utf-8"))
    return {"id": file_id, "name": name, "warning": warning}


def _upload_many(folder, files):
    if not isinstance(files, list):
        raise ValueError("添付ファイルの一覧が不正です。")
    attachments = _child(folder, "attachments")
    return [_upload(attachments, item) for item in files]


def _current(folder):
    path = _child(folder, "output.md")
    data = path.read_bytes()
    stat = path.stat()
    # 同じ本文に戻した場合にも、古い自動保存を受け入れない。
    digest = hashlib.sha256(f"{stat.st_ino}:{stat.st_mtime_ns}:".encode() + data)
    return data.decode("utf-8"), f"{stat.st_mtime_ns}-{digest.hexdigest()[:32]}"


class Store:
    def __init__(self, config: Path):
        self.config = Path(config)
        self.generation_provider = "codex"
        self.path = ""
        self._identity = ""
        self._config_error = False
        self._folders = {}
        self._stamp = None
        if self.config.exists():
            try:
                obj = _load_json(self.config)
                self._identity = _checked(obj["id"])
                if not isinstance(obj["path"], str) or not obj["path"]:
                    raise ValueError
                self.path = obj["path"]
            except (KeyError, TypeError, ValueError, OSError):
                self._config_error = True

    def chat_instructions(self):
        path = self.config.with_name("chat-instructions.json")
        try:
            value = _load_json(path)
            if not isinstance(value, str):
                raise ValueError
            value.encode("utf-8")
            return value
        except FileNotFoundError:
            return ""
        except ValueError:
            raise ValueError("カスタム指示を読み込めません。設定フォルダの chat-instructions.json を確認してください。") from None

    def save_chat_instructions(self, text, previous):
        if not isinstance(text, str):
            raise ValueError("カスタム指示は文字で入力してください。")
        if self.chat_instructions() != previous:
            raise ValueError("別の画面でカスタム指示が変わりました。入力を控え、対話オプションを開き直してください。")
        self.config.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self.config.with_name("chat-instructions.json"), text.strip())

    def _generation_path(self):
        suffix = "" if self.generation_provider == "codex" else "-" + self.generation_provider
        return self.config.with_name("generation" + suffix + ".json")

    def generation_settings(self):
        path = self._generation_path()
        if not path.exists():
            return {}
        value = _load_json(path)
        if not isinstance(value, dict) or not all(isinstance(value.get(k, ""), str) for k in ("model","effort")):
            raise ValueError("議題生成の設定を保存し直してください。")
        for key, allowed in (("amount", (5,10,20,50)), ("memoPercent", (0,25,50,75,100))):
            if key in value and (type(value[key]) is not int or value[key] not in allowed):
                raise ValueError("議題の生成量と比率を設定し直してください。")
        if type(value.get("review", True)) is not bool or not all(
                isinstance(value.get(k, ""), str) for k in ("reviewModel","reviewEffort")):
            raise ValueError("関連議題の判定設定を保存し直してください。")
        if not all(isinstance(value.get(k, ""), str) for k in ("reflectionModel","reflectionEffort")):
            raise ValueError("振り返りの設定を確認してください。")
        return {k: value[k] for k in ("model","effort","amount","memoPercent","review","reviewModel","reviewEffort",
                                      "reflectionModel","reflectionEffort")
                if k in value and value[k] != ""}

    def save_generation_settings(self, settings):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self._generation_path(), settings)

    def configure(self, path: str, *, expected_identity=None):
        selected = _location(path)
        if selected.name.casefold().startswith(_RESTORE_PREFIX.casefold()):
            raise ValueError("復元中の一時フォルダは使用できません。元の ZIP からもう一度復元してください。")
        root = _child(selected, "DeepYomiData")
        if expected_identity is not None and (selected != Path(path) or not root.is_dir()):
            raise ValueError("復元した読書データが見つかりません。復元先を確認してください。")
        if not root.exists():
            if self.path and selected == Path(self.path):
                raise ValueError("以前の保存領域が見つかりません。接続や保存先を確認してください。")
            # 空のライブラリと識別子が揃うまで公開しない。
            with tempfile.TemporaryDirectory(dir=selected) as temp:
                staging = Path(temp) / "DeepYomiData"
                (staging / "library").mkdir(parents=True)
                _write_json(staging / "format.json", {"schema": _SCHEMA, "id": uuid.uuid4().hex})
                staging.rename(root)
        identity, library = self._open(selected)
        if expected_identity is not None and identity != expected_identity:
            raise ValueError("復元先が別のライブラリに変わっています。保存先は変更していません。")
        with tempfile.TemporaryFile(dir=library) as probe:
            probe.write(b"ReadingLab")
            probe.flush()
        self.config.parent.mkdir(parents=True, exist_ok=True)
        _write_json(self.config, {"path": str(selected), "id": identity})
        self.path = str(selected)
        self._identity = identity
        self._config_error = False
        self._stamp = None

    @staticmethod
    def _open(selected):
        root = _child(selected, "DeepYomiData")
        marker = _child(root, "format.json")
        library = _child(root, "library")
        if not marker.is_file() or not library.is_dir():
            raise ValueError("DeepYomiの保存領域が見つかりません。保存先を確認してください。")
        obj = _load_json(marker)
        if not isinstance(obj, dict) or obj.get("schema") != _SCHEMA:
            raise ValueError("未対応の保存形式です。別のフォルダを指定してください。")
        return _checked(obj.get("id")), library

    def _library(self):
        if self._config_error:
            raise ValueError("保存先の設定を読み取れません。フォルダを再指定してください。")
        identity, library = self._open(_location(self.path))
        if identity != self._identity:
            raise ValueError("保存先が別のライブラリに変わっています。再指定してください。")
        return library

    @staticmethod
    def _validate_meta(folder, meta):
        if not isinstance(meta, dict) or meta.get("schema") != _SCHEMA:
            raise ValueError("資料の形式が正しくありません。")
        if not all(isinstance(meta.get(key), str) for key in ("title", "author", "created", "source", "urls", "extra")):
            raise ValueError("資料のタイトル、著者または登録日時を確認してください。")
        if not meta["title"].strip() or "cover" not in meta:
            raise ValueError("資料情報が不足しています。")
        datetime.fromisoformat(meta["created"])
        if meta["cover"] is not None:
            _checked(meta["cover"], _ID + _IMAGE)
        _checked(meta.get("memoVersion"))
        _check_files(meta.get("attachments"))
        _sources(meta.get("urlSources", []), meta["urls"])
        blocked = meta.get("blockedInputs", [])
        if not isinstance(blocked, list) or not all(isinstance(x, str) and re.fullmatch("[a-f0-9]{64}", x) for x in blocked):
            raise ValueError("送信停止の記録を確認してください。")
        json.dumps(meta, ensure_ascii=False, allow_nan=False).encode("utf-8")
        book_id = _checked(meta.get("id"))
        if re.fullmatch(_ID, folder.name) and book_id != folder.name:
            raise ValueError("旧フォルダ名と資料IDが一致しません。")

    def _records(self, library, errors=None):
        # 名前変更後も metadata.json の固定IDで参照する。索引はディスクに保存しない。
        stamp = library.stat().st_mtime_ns
        records = {}
        claims = {}
        damaged = {}
        for path in library.iterdir():
            meta = None
            try:
                if path.is_symlink() or path.is_junction() or not path.is_dir():
                    continue
                names = {entry.name for entry in path.iterdir()}
                legacy = bool(re.fullmatch(_ID, path.name))
                managed = {"output.md", "memo-history"} <= names
                if not managed and not ("metadata.json" in names and (legacy or "topics.json" in names)):
                    continue  # 別アプリのデータや登録途中の一時フォルダ
                if legacy:
                    claims.setdefault(path.name, set()).add(path)
                meta = _load_json(_child(path, "metadata.json"))
                if isinstance(meta, dict) and meta.get("schema") == _SCHEMA:
                    claims.setdefault(_checked(meta.get("id")), set()).add(path)
                elif not (legacy or managed):
                    continue
                self._validate_meta(path, meta)
            except (ValueError, OSError, RecursionError):
                damaged[path] = _damaged(path, " metadata.json を読み込めません。", meta)
                continue
            # 本文や添付一覧を全資料ぶん保持しない。
            records[path] = {k: meta[k] for k in ("id", "title", "author", "created", "cover")}
        for paths in claims.values():
            if len(paths) > 1:
                for path in paths:
                    meta = records.pop(path, None)
                    if path not in damaged:
                        damaged[path] = _damaged(path, "資料IDが重複しています。", meta)
        if errors is not None:
            errors.extend(damaged.values())
        records = {meta["id"]: (path, meta) for path, meta in records.items()}
        self._folders = {bid: path.name for bid, (path, _) in records.items()}
        self._stamp = stamp
        return records

    def _record(self, book_id, *, with_topics=False):
        _checked(book_id)
        library = self._library()
        if self._stamp != library.stat().st_mtime_ns or book_id not in self._folders:
            self._records(library)
        if book_id not in self._folders:
            raise ValueError("資料が見つかりません。ライブラリを開き直してください。")
        folder = _child(library, self._folders[book_id])
        try:
            meta = _load_json(_child(folder, "metadata.json"))
            self._validate_meta(folder, meta)
        except (ValueError, OSError, RecursionError) as exc:
            raise ValueError(f"「{folder.name}」の metadata.json を読み込めません。") from exc
        if meta["id"] != book_id:
            raise ValueError("資料IDが一致しません。ライブラリを開き直してください。")
        # 画面を開いた後に壊れた場合も、古い画面からの上書きを防ぐ。
        topics = _topics(folder)
        return (folder, meta, topics) if with_topics else (folder, meta)

    def _folder(self, book_id):
        return self._record(book_id)[0]

    def rename_folders(self):
        """明示操作時だけ旧ID名の資料を改名する。ファイルの中身には触れない。"""
        library = self._library()
        records = self._records(library)
        taken = {_name_key(p.name) for p in library.iterdir()}
        moved = []
        try:
            for source, meta in sorted(records.values(), key=lambda row: row[1]["created"]):
                bid = meta["id"]
                if source.name != bid:
                    continue
                try:
                    _topics(source)
                except ValueError:
                    continue
                target = _title_path(library, meta["title"], bid, taken=taken)
                _rename(source, target)
                moved.append((source, target))
                taken.add(_name_key(target.name))
        except (ValueError, OSError) as exc:
            for source, target in reversed(moved):
                try:
                    _rename(target, source)
                except (ValueError, OSError) as rollback:
                    raise ValueError("一部のフォルダ名が変更されました。開いているファイルを閉じ、一覧を再確認してください。") from rollback
            raise ValueError("改名できません。開いているファイルを閉じて再試行してください。") from exc
        finally:
            self._stamp = None
        return len(moved)

    def list_books(self, *, probe=True):
        if not self.path and not self._config_error:
            return []
        library = self._library()
        rows = []
        if probe:
            with tempfile.TemporaryFile(dir=library):
                pass
        damaged = []
        for folder, meta in self._records(library, damaged).values():
            try:
                topics = _topics(folder)
            except ValueError:
                damaged.append(_damaged(folder, " topics.json を読み込めません。", meta))
                continue
            shown = [t for t in topics if not t.get("hidden")]
            rows.append({"id": meta["id"], "title": meta["title"], "author": meta["author"],
                         "folderName": folder.name, "legacyFolder": folder.name == meta["id"],
                         "cover": bool(meta["cover"]), "count": len(shown),
                         "active": sum(t.get("state") == "議論中" for t in shown),
                         "created": meta["created"], **self._reflection_view(folder)})
        return sorted(rows, key=lambda row: row["created"], reverse=True) + damaged

    @staticmethod
    def _memo(folder, meta):
        history = _child(folder, "memo-history")
        return _child(history, _checked(meta["memoVersion"]) + ".md").read_bytes().decode("utf-8")

    def download_notes(self, book_id):
        folder, meta = self._record(book_id)
        return dict(title=meta["title"], output=_current(folder)[0])

    def get(self, book_id):
        folder, meta, topics = self._record(book_id, with_topics=True)
        output, revision = _current(folder)
        return {**meta, "cover": bool(meta["cover"]), "memo": self._memo(folder, meta),
                "folderName": folder.name, "legacyFolder": folder.name == book_id,
                "links": self._links(folder, output),
                "topics": topics,
                "output": output, "revision": revision, **self._reflection_view(folder)}

    def _reflection_view(self, folder):
        # Only the read-only view may tolerate errors. Saving must re-read strictly.
        try:
            return dict(reflection=self._reflection(folder))
        except (ValueError, OSError, RecursionError):
            return dict(reflection=None, reflectionError=(
                f"「{folder.name}」の reflection.json を読み込めません。"
                "振り返りの保存を停止しています。ファイルの同期状態やバックアップを確認してください。"))

    @staticmethod
    def _reflection(folder):
        path = _child(folder, "reflection.json")
        try:
            value = _load_json(path)
        except FileNotFoundError:
            return None
        if (not isinstance(value, dict) or type(value.get("revision")) is not int or value["revision"] < 1
                or any(type(value.get(k)) is not int or not 1 <= value[k] <= 5
                       for k in ("workRating","experienceRating"))
                or not isinstance(value.get("impression"), str) or not value["impression"].strip()
                or not isinstance(value.get("completedAt"), str)
                or not isinstance(value.get("analysis", ""), str)):
            raise ValueError("振り返りの形式が正しくありません。")
        datetime.fromisoformat(value["completedAt"])
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        return value

    def save_reflection(self, book_id, revision, value):
        folder = self._folder(book_id)
        try:
            old = self._reflection(folder) or {}
        except (ValueError, OSError, RecursionError) as exc:
            raise ValueError("振り返りを読み込めないため、上書きせずに保存を中止しました。") from exc
        if type(revision) is not int or revision != old.get("revision", 0):
            raise ValueError("振り返りが更新されています。資料を開き直してください。")
        if all(old.get(k) == v for k, v in value.items()):
            return old
        result = dict(analysis="", analyzedAt=None, limited=False)
        result.update(old)
        result.update(value, revision=revision + 1,
                      completedAt=old.get("completedAt") or datetime.now(timezone.utc).isoformat())
        _write_json(_child(folder, "reflection.json"), result)
        return result

    def save_book(self, payload):
        book_id = payload.get("id")
        new = book_id is None or book_id == ""
        if new:
            book_id = uuid.uuid4().hex
        current, old = (None, {}) if new else self._record(book_id)
        meta = {key: payload.get(key, old.get(key, "")) for key in ("title", "author", "source", "urls", "extra")}
        memo = payload.get("memo")
        if not all(isinstance(v, str) for v in (*meta.values(), memo)):
            raise ValueError("読書メモと各項目はテキストで指定してください。")
        meta["title"] = meta["title"].strip()
        if "urlSources" in payload or "urlSources" in old:
            meta["urlSources"] = _sources(payload.get("urlSources", old.get("urlSources")), meta["urls"])
        if "blockedInputs" in old:
            meta["blockedInputs"] = old["blockedInputs"]
        if not meta["title"] or not memo.strip():
            raise ValueError("タイトルと読書メモを入力してください。")
        meta["id"] = book_id
        folder = current
        if new or old["title"] != meta["title"]:
            library = self._library() if new else current.parent
            folder = _title_path(library, meta["title"], book_id, current)
            self._stamp = None
        if new:
            with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
                staging = Path(temp) / book_id
                staging.mkdir()
                for name in ("attachments", "covers", "memo-history", "backups"):
                    (staging / name).mkdir()
                _atomic(staging / "output.md", b"")
                _write_json(staging / "topics.json", [])
                self._commit_metadata(staging, old, payload, meta, memo)
                _rename(staging, folder)
        elif folder.name != current.name:
            _rename(current, folder)
            try:
                self._commit_metadata(folder, old, payload, meta, memo)
            except Exception:
                # 改名後に書き込みできなかった場合も旧タイトルと一致させる。
                _rename(folder, current)
                raise
        else:
            self._commit_metadata(folder, old, payload, meta, memo)
        return self.get(book_id)

    def _commit_metadata(self, folder, old, payload, meta, memo):
        attachments = old.get("attachments", [])
        if "keep" in payload:
            keep = payload["keep"]
            known = {a["id"] for a in attachments}
            if not isinstance(keep, list) or any(not isinstance(key, str) or key not in known for key in keep):
                raise ValueError("添付の指定が変わりました。資料を再度開いてください。")
            attachments = [a for a in attachments if a["id"] in keep]
        attachments = attachments + _upload_many(folder, payload.get("files", []))
        cover = old.get("cover")
        if "cover" in payload:
            cover = None
            if payload["cover"] is not None:
                cover = _upload(_child(folder, "covers"), payload["cover"], cover=True)["id"]
        version = old.get("memoVersion")
        if not old or memo != self._memo(folder, old):
            version = uuid.uuid4().hex
            _atomic(_child(folder, "memo-history") / (version + ".md"), memo.encode("utf-8"))
        meta.update(schema=_SCHEMA, created=old.get("created", datetime.now(timezone.utc).isoformat()),
                    cover=cover, memoVersion=version, attachments=attachments)
        _write_json(_child(folder, "metadata.json"), meta)

    def cover(self, book_id):
        folder, meta = self._record(book_id)
        file_id = _checked(meta["cover"], _ID + _IMAGE)
        file = _child(_child(folder, "covers"), file_id)
        mime = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
        return file.read_bytes(), mime[file.suffix]

    def upload(self, book_id, files):
        return _upload_many(self._folder(book_id), files)

    def read_file(self, book_id, attachment):
        folder = _child(self._folder(book_id), "attachments")
        return self.read_attachment(folder, attachment)

    @staticmethod
    def read_attachment(folder, attachment):
        file_id = _checked(attachment["id"], _ATTACHMENT)
        path = _child(folder, file_id)
        if path.suffix == ".pdf":
            path = _child(folder, file_id + ".txt")
        if path.suffix in {".txt", ".md"}:
            try:
                return path.read_bytes().decode("utf-8-sig"), None
            except UnicodeDecodeError:
                return "", None  # 取込時の warning で通知
        if not path.is_file():
            raise ValueError("参照画像が見つかりません。再登録してください。")
        return "", path

    def save_topics(self, book_id, topics):
        _write_json(_child(self._folder(book_id), "topics.json"), topics)

    def block_input(self, book_id, fingerprint):
        folder, meta = self._record(book_id)
        entries = meta.setdefault("blockedInputs", [])
        if fingerprint not in entries:
            entries.append(fingerprint)
            _write_json(_child(folder, "metadata.json"), meta)

    def save_partial(self, book_id, topic_id, answer_id, text):
        # The caller holds the library lock. Merge into the latest topics so
        # another discussion's answer or a simultaneous edit isn't rolled back.
        folder = self._folder(book_id)
        topics = _topics(folder)
        for topic in topics:
            if topic["id"] == topic_id and topic["busy"]:
                last = topic["messages"][-1]
                if last.get("id") == answer_id and last["status"] == "running":
                    last["text"] = text
                    _write_json(_child(folder, "topics.json"), topics)
                    return
        raise ValueError("途中保存の対象が変更されています。")

    @staticmethod
    def _index_path(folder, output):
        backups = _child(folder, "backups")
        digest = hashlib.sha256(output.encode("utf-8")).hexdigest()
        return _child(backups, "links-" + digest[:32] + ".json")

    def _links(self, folder, output):
        path = self._index_path(folder, output)
        return _load_json(path) if path.is_file() else {}

    def output_links(self, book_id, output):
        return self._links(self._folder(book_id), output)

    def save_output(self, book_id, output, revision, links=None):
        if not isinstance(output, str):
            raise ValueError("考察の本文が不正です。")
        folder = self._folder(book_id)
        before, current = _current(folder)
        conflict = "新しい保存版があります。編集中の文章を退避し、再読み込みしてください。"
        if revision != current:
            if output == before:
                return current  # 保存成功後に通信だけが途切れた場合
            raise ValueError(conflict)
        if output == before:
            return current
        backup = _child(_child(folder, "backups"), current + ".md")
        previous_bytes = before.encode("utf-8")
        # 前回の保存が正本の置換直前で失敗した場合は同じ退避版を再利用する。
        try:
            if backup.read_bytes() != previous_bytes:
                raise ValueError("同じ版のバックアップと内容が異なります。編集中の文章を退避し、保存先を確認してください。")
        except FileNotFoundError:
            _atomic(backup, previous_bytes)
        if links:
            _write_json(self._index_path(folder, output), links)

        # バックアップや一時ファイルの書き込み中に同期された変更を検出する。
        def check_revision():
            if _current(folder)[1] != current:
                raise ValueError(conflict)

        _atomic(_child(folder, "output.md"), output.encode("utf-8"), before_replace=check_revision)
        saved, new_revision = _current(folder)
        if saved != output:  # 外部の変更を次の自動保存の基準にしない。
            raise ValueError(conflict)
        return new_revision

    def backups(self, book_id):
        folder = _child(self._folder(book_id), "backups")
        rows = []
        for path in folder.iterdir():
            if re.fullmatch(_BACKUP + r"\.md", path.name) and _child(folder, path.name).is_file():
                ns = int(path.stem.split("-")[0])
                stamp = datetime.fromtimestamp(ns / 1_000_000_000, timezone.utc)
                rows.append({"id": path.stem, "time": stamp.isoformat()})
        return sorted(rows, key=lambda row: row["id"], reverse=True)

    def preview(self, book_id, backup):
        folder = _child(self._folder(book_id), "backups")
        return _child(folder, _checked(backup, _BACKUP) + ".md").read_bytes().decode("utf-8")
