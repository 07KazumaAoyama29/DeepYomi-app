"""公開版の架空資料だけで ZIP の作成・再照合・中断を検証する。"""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
import warnings
import zipfile

from backup_archive import Cancelled, create_backup, estimate, verify_backup
from storage import Store
from test_preview_upgrade import snapshot, unpack_preview


class BackupArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name).resolve()
        self.data = unpack_preview(self.parent)
        self.dest = self.parent / "読書の控え"
        self.dest.mkdir()
        self.events = []
        self.stop = threading.Event()

    def progress(self, *args):
        self.events.append(args)

    def create(self, progress=None):
        return create_backup(str(self.parent), str(self.dest), progress or self.progress, self.stop)

    def verify(self, path):
        return verify_backup(path, self.progress, self.stop)

    def test_portable_complete_copy_and_independent_verification(self):
        extra = self.data / "library" / "空の観察" / "attachments" / ("a" * 32 + ".txt")
        extra.write_bytes(b"previous attachment" * 85000)
        (self.parent / "auth.json").write_text("private", encoding="utf-8")
        (self.data / ".DS_Store").write_bytes(b"unrelated")
        before = snapshot(self.data)
        info = estimate(self.parent, self.dest)
        result = self.create()
        self.assertEqual(before, snapshot(self.data))
        self.assertTrue(info["sameDrive"])
        self.assertGreater(info["required"], result["bytes"])
        self.assertEqual(result["books"], 2)
        self.assertEqual(result["files"], len(before) - 1)
        self.assertEqual(info["bytes"], sum(len(v) for k, v in before.items() if k.name != ".DS_Store"))
        for stage in ("copy", "verify"):
            self.assertIn((stage, info["bytes"], info["bytes"]), self.events)
        with zipfile.ZipFile(result["path"]) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(result["created"], manifest["created"])
            self.assertEqual(manifest["version"], (Path(__file__).parents[1] / "app/VERSION").read_text().strip())
            names = {"manifest.json", "DeepYomiData/"}
            for path in self.data.rglob("*"):
                name = path.relative_to(self.parent).as_posix()
                if path.name == ".DS_Store":
                    continue
                if path.is_dir():
                    names.add(name + "/")
                else:
                    names.add(name)
                    raw = path.read_bytes()
                    self.assertEqual(archive.read(name), raw)
                    self.assertEqual(manifest["files"][name],
                                     dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest()))
            self.assertEqual(names, set(archive.namelist()))
        # 作成後の資料編集や移動は、過去の ZIP の照合に影響しない。
        extra.write_bytes(b"new")
        with patch.object(zipfile.ZipFile, "extract", side_effect=AssertionError), \
                patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError):
            self.assertEqual(result, self.verify(result["path"]))

    def test_empty_library_and_same_second_keep_every_copy(self):
        other = self.parent / "空"
        other.mkdir()
        Store(self.parent / "location.json").configure(str(other))
        with patch("backup_archive.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 7, 8, 9, 10, 11)
            first = self.create()
            original = Path(first["path"]).read_bytes()
            second = create_backup(other, self.dest, self.progress, self.stop)
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual(Path(first["path"]).read_bytes(), original)
        self.assertEqual(self.verify(second["path"])["books"], 0)
        self.assertEqual(len(list(self.dest.iterdir())), 2)

    def test_low_space_disallowed_destination_and_foreign_files(self):
        with patch("backup_archive.shutil.disk_usage") as space:
            space.return_value.free = 0
            info = estimate(self.parent, self.dest)
            self.assertGreater(info["required"], info["free"])
            with self.assertRaisesRegex(ValueError, "空き容量"):
                self.create()
        for target in (self.data, self.data / "library", Path("relative"), Path(__file__).resolve().parent):
            with self.subTest(target=target), self.assertRaises(ValueError):
                create_backup(self.parent, target, self.progress, self.stop)
        (self.data / "auth.json").write_bytes(b"unrelated")
        with self.assertRaisesRegex(ValueError, "管理対象外"):
            self.create()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_linked_sources_never_read(self):
        output = self.data / "library" / "空の観察" / "output.md"
        original = Path.is_symlink
        with patch.object(Path, "is_symlink", lambda p: p == output or original(p)):
            with self.assertRaisesRegex(ValueError, "リンク"):
                self.create()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_cancel_before_publish_and_io_failure_leave_no_partial(self):
        before = snapshot(self.data)
        self.stop.set()
        with self.assertRaises(Cancelled):
            estimate(self.parent, self.dest, self.progress, self.stop)
        for stage in ("prepare", "copy", "verify"):
            self.stop.clear()

            def stop_at(current, done, total):
                if current == stage:
                    self.stop.set()

            with self.subTest(stage=stage), self.assertRaises(Cancelled):
                self.create(stop_at)
            self.assertEqual(list(self.dest.iterdir()), [])
        self.stop.clear()
        with patch("backup_archive.os.fsync", side_effect=OSError), self.assertRaises(OSError):
            self.create()
        self.assertEqual(before, snapshot(self.data))
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_source_modified_before_publish_and_failed_verification(self):
        output = self.data / "library" / "空の観察" / "output.md"

        def external_edit(stage, done, total):
            if stage == "verify" and done == total:
                output.write_bytes(b"externally edited")

        with self.assertRaisesRegex(ValueError, "変わりました"):
            self.create(external_edit)
        self.assertEqual(output.read_bytes(), b"externally edited")
        with patch("backup_archive._verify", side_effect=zipfile.BadZipFile), self.assertRaises(ValueError):
            self.create()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_preflight_after_inventory_but_before_writing_or_layout_validation(self):
        output = self.data / "library" / "空の観察" / "output.md"
        def check():
            self.assertEqual(list(self.dest.iterdir()), [])
            output.write_bytes(b"modified during check")

        with self.assertRaisesRegex(ValueError, "変わりました"):
            create_backup(self.parent, self.dest, self.progress, self.stop, preflight=check)
        output.rename(self.parent / "held")

        def reject():
            raise ValueError("missing output")
        with self.assertRaisesRegex(ValueError, "missing output"):
            create_backup(self.parent, self.dest, self.progress, self.stop, preflight=reject)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_reject_modified_missing_extra_duplicate_invalid_and_truncated_zip(self):
        original = Path(self.create()["path"])
        with zipfile.ZipFile(original) as src:
            members = {i.filename: src.read(i) for i in src.infolist()}
        output = "DeepYomiData/library/空の観察/output.md"
        broken = self.dest / "broken.zip"
        for name, new in ((output, b"changed"), (output, None), ("manifest.json", b"{}"),
                          ("manifest.json", None), ("DeepYomiData/format.json", None),
                          ("DeepYomiData/library/空の観察 [70fd1802]/covers/", None),
                          ("DeepYomiData/library/空の観察/attachments/" + "a" * 32 + ".md", b"x"),
                          ("DeepYomiData/../x", b"x"), ("x", b"x")):
            with self.subTest(name=name, new=new):
                with zipfile.ZipFile(broken, "w") as dst:
                    for path, data in members.items():
                        if path != name:
                            dst.writestr(path, data)
                    if new is not None:
                        dst.writestr(name, new)
                with self.assertRaises(ValueError):
                    self.verify(broken)
        with warnings.catch_warnings(), zipfile.ZipFile(original, "a") as dst:
            warnings.simplefilter("ignore", UserWarning)
            dst.writestr(output, members[output])
        with self.assertRaises(ValueError):
            self.verify(original)
        with zipfile.ZipFile(broken, "w") as dst:
            for path, data in members.items():
                if path == output:
                    path = zipfile.ZipInfo(path)
                    path.external_attr = (stat.S_IFLNK | 0o777) << 16
                dst.writestr(path, data)
        with self.assertRaises(ValueError):
            self.verify(broken)
        broken.write_bytes(original.read_bytes()[:200])
        with self.assertRaises(ValueError):
            self.verify(broken)
        self.assertFalse((self.dest / "x").exists())
