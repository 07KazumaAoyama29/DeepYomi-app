"""停止中の DeepYomiData を読み取り専用で点検する。設定・AI・通常の再開処理は使わない。"""
from collections import defaultdict
from pathlib import Path
import re

from storage import Store, _BACKUP, _ID, _SCHEMA, _checked, _child, _load_json, _location, _topics


def _text(path):
    return path.read_bytes().decode("utf-8")


def _memo(path):
    if not _text(path).strip():
        raise ValueError


def _binary(path, checkpoint):
    # 元の PDF や画像の再解析は行わない。大きな添付も一定量ずつ読む。
    with path.open("rb") as stream:
        if path.suffix not in {".txt", ".md"} and not stream.read(1):
            raise ValueError
        while stream.read(256 * 1024):
            checkpoint()


def _links(path):
    links = _load_json(path)
    if not isinstance(links, dict):
        raise ValueError
    for link in links.values():
        if (not isinstance(link, dict) or type(link.get("at")) is not int
                or not isinstance(link.get("line"), str) or not isinstance(link.get("ids"), list)
                or not all(isinstance(mid, str) for mid in link["ids"])):
            raise ValueError


class _BookCheck:
    def __init__(self, folder, report, checkpoint):
        self.folder = folder
        self.report = report
        self.claimed_id = None
        self.checkpoint = checkpoint

    def issue(self, file, code):
        # 例外メッセージ、絶対パス、メモ本文、発言、元の添付名は結果に含めない。
        self.report["issues"].append(dict(folderName=self.folder.name, file=file, code=code))

    def read(self, parent, name, reader):
        """各ファイルの失敗を局所化する。parent は点検済みのディレクトリのみ。"""
        self.checkpoint()
        try:
            return reader(_child(parent, name))
        except FileNotFoundError:
            code = "missing"
        except OSError:
            code = "unreadable"
        except (ValueError, RecursionError, OverflowError):
            code = "invalid"
        self.issue((parent / name).relative_to(self.folder).as_posix(), code)
        return None

    def directory(self, name):
        def entries(path):
            return path, {p.name for p in path.iterdir()}
        return self.read(self.folder, name, entries)

    def metadata(self, path):
        meta = _load_json(path)
        # Store._records と同じく、他の項目が壊れていても ID の重複は両方に報告。
        if isinstance(meta, dict) and meta.get("schema") == _SCHEMA:
            self.claimed_id = _checked(meta.get("id"))
        Store._validate_meta(self.folder, meta)
        return meta

    def scan(self, names):
        meta = self.read(self.folder, "metadata.json", self.metadata)
        if "topics.json" in names:
            topics = self.read(self.folder, "topics.json", lambda p: _topics(p.parent)) or []
        else:
            self.issue("topics.json", "missing")
            topics = []
        if "reflection.json" in names:
            self.read(self.folder, "reflection.json", lambda p: Store._reflection(p.parent))
        output = self.read(self.folder, "output.md", _text)
        if output and output.strip():
            self.report["notes"] += 1

        memos = {meta["memoVersion"]} if meta else set()
        files = {a["id"] for a in meta["attachments"]} if meta else set()
        self.report["topics"] += len(topics)
        if any(t["busy"] for t in topics):
            self.issue("topics.json", "unfinished")
        for t in topics:
            if "memoVersion" in t:
                try:
                    memos.add(_checked(t["memoVersion"]))
                except ValueError:
                    self.issue("topics.json", "invalid_memo_reference")
            self.report["messages"] += len(t["messages"])
            for msg in t["messages"]:
                files.update(a["id"] for a in msg.get("files", []))

        history = self.directory("memo-history")
        if history:
            folder, entries = history
            required = {key + ".md" for key in memos}
            versions = {s for s in entries if re.fullmatch(_ID + r"\.md", s)}
            for name in sorted(required | versions):
                self.read(folder, name, _memo)

        self.report["attachments"] += len(files)
        attachments = self.directory("attachments")
        if attachments:
            folder, _ = attachments
            for name in sorted(files):
                self.read(folder, name, lambda p: _binary(p, self.checkpoint))
                if name.endswith(".pdf"):
                    # 抽出できない PDF でも空の .txt は正常。
                    self.read(folder, name + ".txt", _text)
        covers = self.directory("covers")
        if covers and meta and meta["cover"]:
            self.read(covers[0], meta["cover"], lambda p: _binary(p, self.checkpoint))

        backups = self.directory("backups")
        if backups:
            folder, entries = backups
            for name in sorted(entries):
                if re.fullmatch(_BACKUP + r"\.md", name):
                    self.read(folder, name, _text)
                elif re.fullmatch(r"links-" + _ID + r"\.json", name):
                    self.read(folder, name, _links)


def inspect_library(parent: Path | str, *, checkpoint=lambda: None, progress=None) -> dict:
    """既存の親フォルダを指定する。領域自体を開けない場合は ValueError / OSError。

    非表示を含む議題、発言、空白以外の考察がある資料、資料ごとの参照添付を数える。
    破損時の集計は読めた範囲。過去の一覧がないため、丸ごと失われた資料や参照が
    残らないファイルの消失、読み取れるバイナリの内容変化までは判定できない。
    """
    _, library = Store._open(_location(str(parent)))
    report = dict(books=0, topics=0, messages=0, notes=0, attachments=0, issues=[])
    claims = defaultdict(set)
    folders = sorted(library.iterdir())
    for index, folder in enumerate(folders):
        checkpoint()
        if progress:
            progress("scan", index, len(folders))
        book = _BookCheck(folder, report, checkpoint)
        legacy = bool(re.fullmatch(_ID, folder.name))
        try:
            if not _child(library, folder.name).is_dir():
                continue
            names = {p.name for p in folder.iterdir()}
        except (OSError, ValueError):
            report["books"] += 1
            book.issue(".", "inaccessible")
            continue
        if not legacy and not names.intersection({"metadata.json", "topics.json", "output.md",
                                                  "memo-history", "reflection.json"}):
            continue
        report["books"] += 1
        if legacy:
            claims[folder.name].add(book)
        book.scan(names)
        if book.claimed_id:
            claims[book.claimed_id].add(book)
    for books in claims.values():
        if len(books) > 1:
            for book in sorted(books, key=lambda b: b.folder.name):
                book.issue("metadata.json", "duplicate_id")
    report["needsReview"] = len({item["folderName"] for item in report["issues"]})
    report["healthy"] = report["books"] - report["needsReview"]
    return report
