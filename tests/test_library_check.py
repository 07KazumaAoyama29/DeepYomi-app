"""架空の読書資料だけで確認する、書き込みを伴わないライブラリ点検。"""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from library_check import inspect_library
from storage import Store
from test_storage import pdf, picture, topic


class LibraryCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.library = self.root / "DeepYomiData" / "library"
        self.store = Store(self.root / "settings" / "location.json")
        self.store.configure(str(self.root))

    def create(self, title, **fields):
        return self.store.save_book(dict(title=title, memo="非公開の読書メモ", **fields))

    def populated(self):
        book = self.create("雨", cover=picture("PNG"), files=[pdf()])
        bid = book["id"]
        message_files = self.store.upload(bid, [picture("WEBP")])
        question = topic("a", "非公開の質問", hidden=True, memoVersion=book["memoVersion"])
        question["messages"][0]["files"] = message_files + book["attachments"]
        self.store.save_topics(bid, [question, topic("b", memoVersion=book["memoVersion"])])
        self.store.save_output(bid, "非公開の考察", book["revision"])
        current = self.store.save_book(dict(id=bid, memo="変更後の読書メモ"))
        folder = self.library / current["folderName"]
        return folder, [
            "output.md",
            "memo-history/" + current["memoVersion"] + ".md",
            "memo-history/" + book["memoVersion"] + ".md",
            "covers/" + next((folder / "covers").iterdir()).name,
            "attachments/" + book["attachments"][0]["id"],
            "attachments/" + book["attachments"][0]["id"] + ".txt",
            "attachments/" + message_files[0]["id"],
        ]

    def snapshot(self):
        return {p.relative_to(self.root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.root.rglob("*")}

    def test_counts_all_topics_and_distinct_attachments_without_configuring(self):
        self.populated()
        other = self.create("別の資料", files=[pdf(blank=True)])
        self.store.save_output(other["id"], "  \n", other["revision"])
        before = self.snapshot()
        with patch.object(Store, "configure", side_effect=AssertionError), \
                patch.object(tempfile, "TemporaryFile", side_effect=AssertionError):
            report = inspect_library(str(self.root))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(report["issues"], [])
        for key, count in dict(books=2, healthy=2, needsReview=0, topics=2,
                               messages=1, notes=1, attachments=3).items():
            self.assertEqual(report[key], count, key)

    def test_missing_reference_identified_even_when_library_listing_succeeds(self):
        folder, paths = self.populated()
        self.create("正常")
        for name in paths:
            with self.subTest(name=name):
                path = folder / name
                held = path.rename(self.root / "held")
                try:
                    report = inspect_library(self.root)
                    self.assertFalse(path.exists())
                    self.assertEqual((report["healthy"], report["needsReview"]), (1, 1))
                    self.assertIn((folder.name, name), {(i["folderName"], i["file"]) for i in report["issues"]})
                    self.assertTrue(all(i["code"] for i in report["issues"]))
                    self.assertNotIn("非公開", json.dumps(report, ensure_ascii=False))
                finally:
                    held.rename(path)

    def test_corruption_and_interrupted_conversation_are_isolated_and_unchanged(self):
        self.create("正常")
        for name in ("metadata.json", "topics.json", "reflection.json", "output.md"):
            book = self.create(name)
            (self.library / book["folderName"] / name).write_bytes(b"\xff")
        book = self.create("応答中")
        self.store.save_topics(book["id"], [topic("a", busy=True, memoVersion=book["memoVersion"],
                                                  messages=[dict(role="assistant", text="", status="running")])])
        before = self.snapshot()
        report = inspect_library(self.root)
        self.assertEqual(before, self.snapshot())
        self.assertEqual((report["books"], report["healthy"], report["needsReview"]), (6, 1, 5))
        self.assertEqual({i["folderName"] for i in report["issues"]},
                         {"metadata.json", "topics.json", "reflection.json", "output.md", "応答中"})

    def test_duplicate_id_marks_both_folders(self):
        book = self.create("元の資料")
        shutil.copytree(self.library / book["folderName"], self.library / "コピー")
        report = inspect_library(self.root)
        self.assertEqual((report["books"], report["needsReview"]), (2, 2))
        self.assertEqual({i["folderName"] for i in report["issues"]}, {"元の資料", "コピー"})
        path = self.library / "コピー" / "metadata.json"
        meta = json.loads(path.read_bytes())
        meta["title"] = ""
        path.write_text(json.dumps(meta), encoding="utf-8")
        report = inspect_library(self.root)
        self.assertEqual(report["healthy"], 0)
        self.assertEqual({i["folderName"] for i in report["issues"] if i["code"] == "duplicate_id"},
                         {"元の資料", "コピー"})

    def test_empty_image_and_missing_topics_do_not_hide_other_issues(self):
        folder, paths = self.populated()
        cover = next(p for p in paths if p.startswith("covers/"))
        (folder / cover).write_bytes(b"")
        (folder / "topics.json").rename(self.root / "held")
        report = inspect_library(self.root)
        self.assertEqual(report["needsReview"], 1)
        self.assertEqual({(i["file"], i["code"]) for i in report["issues"]},
                         {("topics.json", "missing"), (cover, "invalid")})

    def test_history_and_quote_links_are_checked_independently(self):
        book = self.create("引用")
        links = {"a": dict(at=0, line="### 雨", ids=["m1"])}
        self.store.save_output(book["id"], "### 雨\n", book["revision"], links)
        backups = self.library / book["folderName"] / "backups"
        index = next(backups.glob("links-*.json"))
        old = next(backups.glob("*.md"))
        index.write_bytes(b'{"a":false}')
        old.write_bytes(b"\xff")
        report = inspect_library(self.root)
        self.assertEqual(report["needsReview"], 1)
        self.assertEqual({i["file"] for i in report["issues"]},
                         {"backups/" + old.name, "backups/" + index.name})

    def test_linked_file_is_reported_without_opening_it(self):
        book = self.create("リンク")
        output = self.library / book["folderName"] / "output.md"
        is_link, original_open = Path.is_symlink, Path.open

        def guarded(path, *args, **kwargs):
            self.assertNotEqual(path, output)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, "is_symlink", lambda p: p == output or is_link(p)), \
                patch.object(Path, "open", guarded):
            report = inspect_library(self.root)
        self.assertIn("output.md", {i["file"] for i in report["issues"]})

    def test_missing_or_unknown_library_never_initialized(self):
        empty = self.root / "empty"
        empty.mkdir()
        marker = self.library.parent / "format.json"
        marker.write_text('{"schema":"future"}', encoding="utf-8")
        before = self.snapshot()
        for parent in (empty, self.root):
            with self.assertRaises((ValueError, OSError)):
                inspect_library(parent)
        self.assertEqual(before, self.snapshot())
