"""一時ライブラリだけを使う、保存・復旧・参照範囲の回帰テスト。"""

import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from storage import Store, _child


def file(name, data):
    return {"name": name, "data": base64.b64encode(data).decode()}


def topic(key, text="", **extra):
    messages = [dict(role="user", status="done", text=text)] if text else []
    return {"id": key, "title": "雨は？", "state": "議論中", "messages": messages,
            "hidden": False, "busy": False, **extra}


def picture(fmt):
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "#3d2f9f").save(buf, format=fmt)
    return file("参考." + fmt.lower(), buf.getvalue())


def pdf(*, blank=False):
    """引用できる本文のページと、文字のないページ。"""
    writer, buf = PdfWriter(), io.BytesIO()
    name = NameObject
    if not blank:
        page = writer.add_blank_page(width=240, height=240)
        font = DictionaryObject({
            name("/Type"): name("/Font"),
            name("/Subtype"): name("/Type1"),
            name("/BaseFont"): name("/Helvetica"),
        })
        page[name("/Resources")] = DictionaryObject({
            name("/Font"): DictionaryObject({name("/F1"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 24 120 Td (Cloud-72) Tj ET")
        page[name("/Contents")] = writer._add_object(stream)
    writer.add_blank_page(width=240, height=240)
    writer.write(buf)
    return file("空.pdf", buf.getvalue())


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # macOS may expose /var as a symlink to /private/var.
        self.root = Path(temp.name).resolve()
        self.config = self.root / "prefs" / "config.json"
        self.library = self.root / "DeepYomiData" / "library"
        self.store = Store(self.config)
        self.assertEqual(self.store.list_books(), [])
        self.store.configure(str(self.root))

    def create(self, **fields):
        return self.store.save_book({"title": "空", "memo": "雨は？\n雲は？", **fields})

    def legacy(self, **fields):
        book = self.create(**fields)
        (self.library / book["folderName"]).rename(self.library / book["id"])
        return book["id"]

    def test_title_names_uniqueness_and_hostile_input(self):
        first = self.create(title="雲の観察")
        second = self.create(title="雲の観察")
        self.assertEqual(first["folderName"], "雲の観察")
        self.assertEqual(second["folderName"], f"雲の観察 [{second['id'][:8]}]")
        occupied = self.library / "Title"
        occupied.write_bytes(b"preserve")
        other = self.create(title="title")
        self.assertEqual(other["folderName"], f"title [{other['id'][:8]}]")
        self.assertEqual(occupied.read_bytes(), b"preserve")
        for title in ("../..", "..", "CON", "Lpt¹.txt", "AUX .jpg", "COM3", "LPT9.", "f"*32,
                      "CON" + " "*100 + "Z", r"C:\a/b:*?<>|" + '"', "\0危険.", "本📚"*100):
            b = self.create(title=title)
            name = b["folderName"]
            self.assertNotRegex(name, r'[<>:"/\\|?*\0-\x1f]|[ .]$')
            self.assertFalse(Path(name).is_reserved(), name)
            self.assertLessEqual(len(name.encode("utf-16-le")), 160)
            self.assertLessEqual(len(name.encode("utf-8")), 255)
            self.assertFalse(b["legacyFolder"])
            self.assertEqual((self.library / name).resolve().parent, self.library.resolve())
            self.assertTrue((self.library / name / "output.md").is_file())
            self.assertEqual(self.store.get(b["id"])["title"], title)

    def test_unicode_and_case_collisions(self):
        occupied = self.library / unicodedata.normalize("NFD", "ガラスBook")
        occupied.write_bytes(b"preserve")
        book = self.create(title="ガラスbook")
        self.assertEqual(unicodedata.normalize("NFC", book["folderName"]),
                         f"ガラスbook [{book['id'][:8]}]")
        self.assertEqual(occupied.read_bytes(), b"preserve")
        original = self.create(title="ガラスMemo")
        self.store.save_output(original["id"], "原稿", original["revision"])
        changed = self.create(id=original["id"], title=unicodedata.normalize("NFD", "ガラスmemo"))
        self.assertEqual(unicodedata.normalize("NFC", changed["folderName"]), "ガラスmemo")
        self.assertEqual(Store(self.config).get(original["id"])["output"], "原稿")

    def test_app_directory_is_excluded(self):
        app = self.root / "DeepYomi"
        internal = app / "_internal"
        internal.mkdir(parents=True)
        with patch("storage._APP", app):
            for path in (app, internal):
                with self.assertRaises(ValueError):
                    self.store.configure(str(path))

    @unittest.skipUnless(os.name == "posix", "POSIX links and FIFOs")
    def test_real_posix_links_and_fifo(self):
        other = self.root / "other"
        other.mkdir()
        (other / "DeepYomiData").symlink_to(self.library.parent, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.store.configure(str(other))
        book = self.create()
        folder = self.library / book["folderName"]
        (self.root / "linked").hardlink_to(folder / "output.md")
        with self.assertRaises(ValueError):
            self.store.get(book["id"])
        os.mkfifo(folder / "reflection.json")
        with self.assertRaises(ValueError):
            _child(folder, "reflection.json")

    def test_legacy_title_edit_preserves_everything(self):
        bid = self.legacy(cover=picture("WEBP"), files=[picture("PNG")])
        self.store = Store(self.config)
        book = self.store.get(bid)
        self.assertTrue(book["legacyFolder"])
        edited = self.create(id=bid, author="名前")
        self.assertEqual(edited["folderName"], bid)
        self.store.save_topics(bid, [topic("q", "雨")])
        links = {"q": {"ids": ["m"]}}
        v1 = self.store.save_output(bid, "版1", book["revision"])
        v2 = self.store.save_output(bid, "版2", v1, links)
        reflection = self.store.save_reflection(bid, 0, dict(workRating=4, experienceRating=5, impression="記録"))
        other_store = Store(self.config)
        other_store.list_books()
        updated = self.create(id=bid, title="空と海")
        self.assertEqual(updated["folderName"], "空と海")
        self.assertFalse(updated["legacyFolder"])
        self.assertFalse((self.library / bid).exists())
        self.assertEqual(other_store.get(bid), updated)
        self.assertEqual(other_store.preview(bid, v1), "版1")
        self.assertEqual(updated["revision"], v2)
        self.assertEqual(updated["links"], links)
        self.assertEqual(updated["reflection"], reflection)
        self.assertEqual(updated["memoVersion"], book["memoVersion"])
        self.assertEqual(updated["topics"][0]["messages"][0]["text"], "雨")
        self.assertEqual(other_store.cover(bid)[1], "image/webp")
        self.assertTrue(other_store.read_file(bid, updated["attachments"][0])[1].is_file())
        other_store.save_output(bid, "続き", v2)
        self.assertEqual(self.store.get(bid)["output"], "続き")

    def test_explicit_migration_handles_collisions_and_is_idempotent(self):
        a, b = self.legacy(), self.legacy()
        occupied = self.library / "空"
        occupied.mkdir()
        dummy = occupied / "metadata.json"
        dummy.write_bytes(b"unrelated")
        metadata = (self.library / a / "metadata.json").read_bytes()
        self.store = Store(self.config)
        self.assertEqual({row["folderName"] for row in self.store.list_books()}, {a, b})
        self.assertEqual(self.store.rename_folders(), 2)
        self.assertEqual(self.store.rename_folders(), 0)
        for bid in (a, b):
            self.assertEqual(self.store.get(bid)["folderName"], f"空 [{bid[:8]}]")
        self.assertEqual(dummy.read_bytes(), b"unrelated")
        self.assertEqual((self.library / self.store.get(a)["folderName"] / "metadata.json").read_bytes(), metadata)

    def test_failed_rename_or_edit_rolls_back(self):
        a = self.legacy(title="空")
        b = self.legacy(title="海")
        self.store = Store(self.config)
        rename = Path.rename

        def fail_second(path, target):
            if path.name == b:
                raise PermissionError("locked")
            return rename(path, target)

        with patch.object(Path, "rename", fail_second), self.assertRaises(ValueError):
            self.store.rename_folders()
        self.assertEqual({p.name for p in self.library.iterdir()}, {a, b})
        with self.assertRaises(ValueError):
            self.create(id=a, title="更新", files=[file("不正.jpg", b"bad")])
        self.assertEqual(self.store.get(a)["title"], "空")
        self.assertEqual(self.store.get(a)["folderName"], a)

    def test_duplicate_ids_cannot_redirect_edits(self):
        a = self.create()
        good = self.create(title="別資料")
        folder = self.library / a["folderName"]
        duplicate = self.library / a["id"]
        duplicate.mkdir()
        (duplicate / "metadata.json").write_bytes((folder / "metadata.json").read_bytes())
        (duplicate / "topics.json").write_bytes(b"[]")
        rows = self.store.list_books()
        self.assertEqual(rows[0]["id"], good["id"])
        self.assertEqual(len(rows), 3)
        self.assertTrue(all("重複" in row["loadError"] for row in rows[1:]))
        self.assertEqual(self.store.rename_folders(), 0)
        with self.assertRaises(ValueError):
            self.store.save_topics(a["id"], [topic("wrong")])
        self.assertEqual((folder / "topics.json").read_bytes(), b"[]")
        self.assertEqual((duplicate / "topics.json").read_bytes(), b"[]")

    def test_library_separation_and_reopen(self):
        unrelated = self.library / "notes.md"
        unrelated.write_bytes(b"ignored")
        a, b = self.create(cover=picture("WEBP")), self.create()
        self.assertNotEqual(a["id"], b["id"])
        topics = [topic("a", "雨を調べる"), topic("b", hidden=True)]
        self.store.save_topics(a["id"], topics)
        self.store.save_output(a["id"], "未解決", a["revision"])
        reopened = Store(self.config)
        self.assertEqual(reopened.path, str(self.root.resolve()))
        rows = {row["id"]: row for row in reopened.list_books()}
        self.assertEqual(set(rows), {a["id"], b["id"]})
        self.assertTrue(rows[a["id"]]["cover"])
        self.assertEqual(rows[a["id"]]["active"], 1)
        self.assertEqual(reopened.cover(a["id"])[1], "image/webp")
        self.assertFalse(rows[b["id"]]["cover"])
        self.assertEqual(reopened.get(a["id"])["output"], "未解決")
        self.assertEqual(reopened.get(a["id"])["topics"], topics)
        self.assertEqual(reopened.get(b["id"]), b)
        self.assertEqual(unrelated.read_bytes(), b"ignored")
        self.assertFalse(self.create(id=a["id"], cover=None)["cover"])

    def test_broken_files_are_isolated_repairable_and_never_overwritten(self):
        good = self.create(title="正常")
        bad = self.create(title="資料:上巻")
        folder = self.library / bad["folderName"]
        for filename in ("metadata.json", "topics.json"):
            path = folder / filename
            original = path.read_bytes()
            malformed = [b"{", b"\xff", b"null", b"[null]", b"{}", b"[" * 1100]
            if filename == "metadata.json":
                fields = json.loads(original)
                malformed += [json.dumps({**fields, **update}).encode() for update in
                              ({"cover": 1}, {"title": "\ud800"}, {"attachments": [{}]}, {"memoVersion": "../"})]
            else:
                malformed += [b"[{}]", json.dumps([topic("q", messages=[None])]).encode(),
                              json.dumps([topic("q"), topic("q")]).encode()]
            for data in malformed:
                with self.subTest(filename=filename, data=data[:20]):
                    path.write_bytes(data)
                    with self.assertRaises(ValueError):
                        self.store.save_topics(bad["id"], [])
                    rows = self.store.list_books()
                    self.assertEqual(len(rows), 2)
                    self.assertEqual(rows[0]["id"], good["id"])
                    self.assertIn(filename, rows[1]["loadError"])
                    self.assertEqual(rows[1]["folderName"], bad["folderName"])
                    self.assertFalse(rows[1]["id"])
                    self.assertTrue(rows[1]["title"])
                    if filename == "topics.json":
                        self.assertEqual(rows[1]["title"], bad["title"])
                    json.dumps(rows, ensure_ascii=False, allow_nan=False).encode("utf-8")
                    self.assertEqual(self.store.get(good["id"])["title"], good["title"])
                    with self.assertRaises(ValueError):
                        self.create(id=bad["id"], title="上書き")
                    with self.assertRaises(ValueError):
                        self.store.save_output(bad["id"], "上書き", bad["revision"])
                    self.assertEqual(path.read_bytes(), data)
            normal = self.create(id=good["id"], title="正常", author="修正")
            self.assertEqual(normal["author"], "修正")
            self.store.save_topics(good["id"], [topic("q")])
            self.assertEqual(self.store.get(good["id"])["topics"], [topic("q")])
            path.write_bytes(original)
            self.assertEqual(self.store.get(bad["id"]), bad)
            self.assertFalse(any(row.get("loadError") for row in self.store.list_books()))

    def test_inaccessible_legacy_books_defer_migration_until_repaired(self):
        bid = self.legacy(title="旧資料")
        good = self.create(title="正常")
        folder = self.library / bid
        read = Path.read_bytes
        for name in ("topics.json", "metadata.json"):
            path = folder / name
            original = path.read_bytes()

            def denied(target):
                if target == path:
                    raise PermissionError("テスト")
                return read(target)

            with patch.object(Path, "read_bytes", denied):
                normal, issue = self.store.list_books()
                self.assertEqual(normal["id"], good["id"])
                self.assertIn(name, issue["loadError"])
                self.assertEqual(issue["folderName"], bid)
                self.assertFalse(issue["legacyFolder"])
                self.assertEqual(self.store.rename_folders(), 0)
                with self.assertRaises(ValueError):
                    self.store.save_topics(bid, [])
            self.assertEqual(path.read_bytes(), original)
            path.rename(folder / "held")
            self.assertIn(name, self.store.list_books()[-1]["loadError"])
            (folder / "held").rename(path)
        self.assertEqual(self.store.rename_folders(), 1)
        self.assertEqual(self.store.get(bid)["title"], "旧資料")

    def test_linked_files_are_not_opened(self):
        good = self.create(title="正常")
        bad = self.create(title="リンク")
        folder = self.library / bad["folderName"]
        is_link, read = Path.is_symlink, Path.read_bytes
        for name in ("metadata.json", "topics.json"):
            path = folder / name

            def guarded(target):
                self.assertNotEqual(target, path)
                return read(target)

            with patch.object(Path, "is_symlink", lambda p: p == path or is_link(p)), \
                    patch.object(Path, "read_bytes", guarded):
                normal, issue = self.store.list_books()
                self.assertEqual(normal["id"], good["id"])
                self.assertIn(name, issue["loadError"])
                with self.assertRaises(ValueError):
                    self.store.save_topics(bad["id"], [])

    def test_missing_location_never_recreated(self):
        a = self.create()
        detached = self.root / "disconnected"
        self.library.parent.rename(detached)
        reopened = Store(self.config)
        with self.assertRaises(ValueError):
            reopened.list_books()
        with self.assertRaises(ValueError):
            reopened.configure(str(self.root))
        self.assertFalse(self.library.parent.exists())
        detached.rename(self.library.parent)
        self.assertEqual(reopened.get(a["id"]), a)

    def test_separate_from_personal_library(self):
        shared = self.root / "shared"
        personal = shared / "ReadingLabData"
        personal.mkdir(parents=True)
        marker = personal / "format.json"
        marker.write_bytes(b"private")
        self.store.configure(str(shared))
        self.create()
        self.assertTrue((shared / "DeepYomiData" / "library").is_dir())
        with self.assertRaises(ValueError):
            self.store.configure(str(personal))
        self.assertEqual(list(personal.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"private")

    def test_location_conflicts(self):
        for bad in (str(Path(__file__).resolve().parent), "relative", str(self.library)):
            with self.assertRaises(ValueError):
                self.store.configure(bad)
        other = self.root / "other"
        conflict = other / "DeepYomiData"
        conflict.mkdir(parents=True)
        (conflict / "personal.txt").write_bytes(b"preserve")
        with self.assertRaises(ValueError):
            self.store.configure(str(other))
        self.assertFalse((conflict / "library").exists())
        self.assertEqual(self.store.path, str(self.root.resolve()))

    def test_invalid_upload_never_publishes_partial_book(self):
        with self.assertRaises(ValueError):
            self.create(files=[picture("PNG"), file("不正.jpg", b"invalid")])
        self.assertEqual(list(self.library.iterdir()), [])

    def test_rejects_reported_hardlink(self):
        a = self.create()
        output = self.library / a["folderName"] / "output.md"
        real_stat = Path.stat

        def linked(path, **kwargs):
            result = real_stat(path, **kwargs)
            if path == output:
                # 権限を追加せず、外部にもリンクがある場合の stat だけを模擬する。
                return os.stat_result((*result[:3], 2, *result[4:]))
            return result

        with patch.object(Path, "stat", linked):
            with self.assertRaises(ValueError):
                self.store.get(a["id"])
            with self.assertRaises(ValueError):
                self.store.save_output(a["id"], "禁止", a["revision"])
        self.assertEqual(output.read_bytes(), b"")

    def test_memo_versions_and_edit(self):
        for fields in ({"title": "　 "}, {"memo": "\n\t"}):
            with self.assertRaises(ValueError):
                self.create(**fields)
        a = self.create(cover=picture("JPEG"), files=[picture("PNG")])
        bid = a["id"]
        topics = [topic("a", memoVersion=a["memoVersion"], quote="雨は？")]
        self.store.save_topics(bid, topics)
        self.store.save_output(bid, "初稿\n", a["revision"])
        self.assertEqual(self.create(id=bid, title="空と海")["memoVersion"], a["memoVersion"])
        updated = self.create(id=bid, memo="次の章", keep=[], source="本文", extra="補足",
                              urls="https://example.org/\nhttps://example.com/")
        self.assertEqual(updated["topics"], topics)
        self.assertEqual(updated["output"], "初稿\n")
        self.assertTrue(updated["cover"])
        self.assertEqual(updated["attachments"], [])
        history = self.library / updated["folderName"] / "memo-history"
        self.assertNotEqual(updated["memoVersion"], a["memoVersion"])
        self.assertEqual((history / (a["memoVersion"] + ".md")).read_text("utf-8"), a["memo"])
        self.assertEqual(updated["source"], "本文")
        self.assertEqual(updated["memo"], "次の章")

    def test_pdf_partial_and_unreadable_images_chat(self):
        a = self.create(files=[pdf(), pdf(blank=True), picture("PNG"), picture("WEBP")])
        bid = a["id"]
        partial, empty, img, webp = a["attachments"]
        self.assertIn("Cloud-72", self.store.read_file(bid, partial)[0])
        self.assertIn("2", partial["warning"])
        self.assertIn("メモ", empty["warning"])
        self.assertEqual(self.store.read_file(bid, empty), ("", None))
        self.assertEqual(self.store.read_file(bid, img)[1].suffix, ".png")
        self.assertEqual(self.store.read_file(bid, webp)[1].suffix, ".webp")
        chat = self.store.upload(bid, [file("質問.md", "メモ".encode("utf-8-sig"))])[0]
        self.assertEqual(self.store.read_file(bid, chat), ("メモ", None))
        self.assertNotIn(chat, self.store.get(bid)["attachments"])
        self.assertNotIn("Cloud-72", str(a))

    def test_restore_and_compare_and_swap(self):
        a = self.create()
        bid = a["id"]
        draft = "🔍 # 一稿\n"
        v1 = self.store.save_output(bid, draft, a["revision"])
        v2 = self.store.save_output(bid, "手動", v1)
        with self.assertRaises(ValueError):
            self.store.save_output(bid, "遅れた自動保存", v1)
        self.assertEqual((self.library / a["folderName"] / "output.md").read_bytes(), "手動".encode())
        versions = self.store.backups(bid)
        self.assertIn(v1, [item["id"] for item in versions])
        preview = self.store.preview(bid, v1)
        self.assertEqual(preview, draft)
        v3 = self.store.save_output(bid, preview, v2)
        self.assertEqual(self.store.preview(bid, v2), "手動")
        self.assertEqual(self.store.get(bid)["output"], draft)
        self.assertNotEqual(v1, v3)
        self.store.save_output(bid, "", v3)
        self.assertEqual(self.store.get(bid)["output"], "")

    def test_failed_replace_preserves_original(self):
        a = self.create()
        bid = a["id"]
        revision = self.store.save_output(bid, "変更前", a["revision"])
        real = os.replace

        def failing(src, dst):
            if Path(dst).name == "output.md":
                raise PermissionError("test")
            real(src, dst)

        with patch("storage.os.replace", side_effect=failing), self.assertRaises(PermissionError):
            self.store.save_output(bid, "変更後", revision)
        self.assertEqual(self.store.get(bid)["output"], "変更前")
        self.store.save_output(bid, "変更後", revision)
        self.assertEqual(self.store.get(bid)["output"], "変更後")

    def test_conflicting_backup_keeps_both_files(self):
        book = self.create()
        bid = book["id"]
        revision = self.store.save_output(bid, "元の版", book["revision"])
        backup = self.library / book["folderName"] / "backups" / (revision + ".md")
        backup.write_bytes("別の保存内容".encode())
        with self.assertRaisesRegex(ValueError, "バックアップ"):
            self.store.save_output(bid, "自動保存", revision)
        self.assertEqual(self.store.get(bid)["output"], "元の版")
        self.assertEqual(self.store.preview(bid, revision), "別の保存内容")

    def test_external_edit_during_save_is_not_accepted_as_our_revision(self):
        # 同期アプリなどによる変更を、バックアップ直後と正本置換直後に再現。
        replace = os.replace
        for after in ("backup", "output"):
            with self.subTest(after=after):
                book = self.create()
                bid = book["id"]
                revision = self.store.save_output(bid, "元の版", book["revision"])
                folder = self.library / book["folderName"]
                output = folder / "output.md"
                trigger = output if after == "output" else folder / "backups" / (revision + ".md")

                def sync(src, dest):
                    replace(src, dest)
                    if Path(dest) == trigger:
                        output.write_bytes("外部の変更".encode())

                with patch("storage.os.replace", side_effect=sync), self.assertRaisesRegex(ValueError, "退避"):
                    self.store.save_output(bid, "編集画面の原稿", revision)
                self.assertEqual(self.store.get(bid)["output"], "外部の変更")
                self.assertEqual(self.store.preview(bid, revision), "元の版")

    def test_quote_links_follow_saved_versions(self):
        b = self.create()
        bid = b["id"]
        old = "既存の考察"
        revision = self.store.save_output(bid, old, b["revision"])
        links = {"A":{"at":7,"line":"### 問い","ids":["m1"]}}
        text = old + "\n\n### 問い\n\n> 発言\n\n"
        revision = self.store.save_output(bid, text, revision, links)
        self.assertEqual(Store(self.config).get(bid)["links"],links)
        self.assertEqual(self.store.get(bid)["output"],text)
        self.store.save_output(bid, old, revision)
        self.assertEqual(self.store.get(bid)["links"],{})
        self.assertEqual(self.store.output_links(bid,text),links)

    def test_no_cross_book_or_path_input(self):
        a = self.create(title="../../a", files=[picture("PNG")])
        b = self.create()
        foreign = a["attachments"][0]
        with self.assertRaises(ValueError):
            self.create(id=b["id"], keep=[foreign["id"]])
        with self.assertRaises(ValueError):
            self.store.read_file(b["id"], foreign)
        for invalid in ("..", "../" + a["id"], "a:b", "\\\\share", "NUL", "a" * 32 + "."):
            with self.assertRaises(ValueError):
                self.store.get(invalid)
            with self.assertRaises(ValueError):
                self.store.preview(a["id"], invalid)
            with self.assertRaises(ValueError):
                self.store.read_file(a["id"], {"id": invalid})
        with self.assertRaises(ValueError):
            self.create(id=a["id"], files=[file("../file.txt", b"x")])
        self.assertEqual(self.store.get(a["id"]), a)


if __name__ == "__main__":
    unittest.main()
