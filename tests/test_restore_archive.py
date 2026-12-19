"""Restore only synthetic preview records in a private temporary directory."""
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from backup_archive import Cancelled, create_backup
from library_check import inspect_library
from reading import ReadingLab
from restore_archive import preview_restore, restore_backup
from storage import Store
from test_preview_upgrade import snapshot, unpack_preview
from test_reading import Fake


class RestoreArchiveTests(unittest.TestCase):
    def setUp(self):
        # Leave room for versioned note filenames under a long Windows temp root.
        temp = tempfile.TemporaryDirectory(prefix="")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.source = unpack_preview(self.home)
        self.before = snapshot(self.source)
        self.dest = self.home / "先"
        self.dest.mkdir()
        self.stop = threading.Event()
        created = create_backup(self.home, self.home, self.progress, self.stop)
        self.archive = Path(created["path"])
        self.original = self.archive.read_bytes()
        self.info = preview_restore(self.archive, self.progress, self.stop)

    @staticmethod
    def progress(stage, done, total):
        pass

    def restore(self, destination=None, progress=None):
        return restore_backup(self.archive, destination or self.dest, self.info["token"],
                              progress or self.progress, self.stop)

    def assert_originals(self):
        self.assertEqual(self.archive.read_bytes(), self.original)
        self.assertEqual(snapshot(self.source), self.before)

    def test_preview_and_restore_alongside_original_preserves_files_and_history(self):
        self.assertEqual(self.info["books"], 2)
        self.assertEqual(self.info["files"], len(self.before))
        self.assertEqual(self.info["bytes"], sum(map(len, self.before.values())))
        self.assertGreaterEqual(self.info["required"], self.info["bytes"])
        self.assertEqual(self.info["version"], (Path(__file__).parents[1] / "app/VERSION").read_text().strip())
        self.assertTrue(self.info["token"])
        self.assertEqual(list(self.dest.iterdir()), [])
        with patch.object(Store, "configure", side_effect=AssertionError), \
                patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError):
            restored = self.restore(self.home)
        parent = Path(restored["parent"])
        self.assertEqual(parent.parent, self.home)
        self.assertRegex(parent.name, r"^DeepYomi-Restored-\d{8}-\d{6}")
        self.assertEqual(restored["identity"], json.loads(self.before[Path("format.json")])["id"])
        self.assertEqual(restored["report"], inspect_library(self.home))
        root = parent / "DeepYomiData"
        self.assertEqual({p.relative_to(root) for p in root.rglob("*")},
                         {p.relative_to(self.source) for p in self.source.rglob("*")})
        for rel, data in self.before.items():
            if rel.name == "topics.json":
                expected = json.loads(data)
                for topic in expected:
                    topic.update(session=None, seen=None)
                self.assertEqual(json.loads((root / rel).read_bytes()), expected)
            else:
                self.assertEqual((root / rel).read_bytes(), data, rel)
        first = snapshot(parent)
        again = self.restore(self.home)
        self.assertNotEqual(Path(again["parent"]), parent)
        self.assertEqual(snapshot(parent), first)
        self.assert_originals()

    def test_migration_restarts_cli_without_reusing_original_session(self):
        restored = self.restore()
        config = self.home / "new-profile" / "location.json"
        lab = ReadingLab(Store(config), Fake())
        self.addCleanup(lab.shutdown)
        lab.store.configure(restored["parent"])
        bid, = (r["id"] for r in lab.store.list_books() if r["count"])
        book = lab.get(bid)
        topic = book["topics"][1]
        # No manual "fresh" override. The old session must never be resumed.
        lab.dispatch("send", dict(id=bid, topic=topic["id"], text="続き", revision=book["revision"]))
        deadline = time.monotonic() + 5
        while lab.jobs and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(lab.jobs)
        prompt, params = lab.ai.calls[0]
        self.assertIsNone(params["session"])
        self.assertIn("雨粒はなぜ落ちる？", prompt)
        resumed = Store(config).get(bid)["topics"][1]
        self.assertEqual(resumed["messages"][:-2], topic["messages"])
        self.assertEqual(resumed["messages"][-1]["status"], "done")
        self.assertTrue(resumed["session"])
        self.assert_originals()

    def test_different_valid_zip_after_preview_is_rejected(self):
        other = self.home / "別の記録"
        other.mkdir()
        Store(other / "config.json").configure(str(other))
        new = create_backup(other, self.home, self.progress, self.stop)
        self.archive.write_bytes(Path(new["path"]).read_bytes())
        self.assertEqual(preview_restore(self.archive, self.progress, self.stop)["books"], 0)
        with self.assertRaises(ValueError):
            self.restore()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_verified_manifest_does_not_bypass_library_validation(self):
        # ZIP metadata and hashes match, but a referenced PDF is missing.
        pdf, = self.source.rglob("*.pdf")
        pdf.rename(self.home / "held.pdf")
        bad = create_backup(self.home, self.home, self.progress, self.stop)
        with self.assertRaises(ValueError):
            info = preview_restore(bad["path"], self.progress, self.stop)
            restore_backup(bad["path"], self.dest, info["token"], self.progress, self.stop)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_unknown_schema_unsafe_path_link_and_damaged_zip(self):
        with zipfile.ZipFile(self.archive) as src:
            files = {name: src.read(name) for name in src.namelist()}
        invalid = self.home / "invalid.zip"
        marker = "DeepYomiData/format.json"
        output = "DeepYomiData/library/空の観察/output.md"
        for kind in ("schema", "link", "outside", "checksum"):
            changed = files.copy()
            if kind == "schema":
                manifest = json.loads(files["manifest.json"])
                raw = json.dumps(dict(json.loads(files[marker]), schema="future")).encode()
                changed[marker] = raw
                manifest["files"][marker] = dict(size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
                changed["manifest.json"] = json.dumps(manifest).encode()
            elif kind == "outside":
                changed["../escaped"] = b"unrelated"
            elif kind == "checksum":
                changed[output] = b"new content"
            with zipfile.ZipFile(invalid, "w") as archive:
                for name, value in changed.items():
                    if kind == "link" and name == output:
                        name = zipfile.ZipInfo(name)
                        name.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(name, value)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                preview_restore(invalid, self.progress, self.stop)
        self.assertFalse((self.home / "escaped").exists())
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assert_originals()

    def test_reject_low_space_and_disallowed_destinations(self):
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(ValueError, "空き容量"):
                self.restore()
        for target in (self.source, self.source / "library", Path("relative"), self.archive):
            with self.subTest(target=target), self.assertRaises((ValueError, OSError)):
                self.restore(target)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assert_originals()

    @unittest.skipUnless(os.name == "nt", "Windows path limit")
    def test_long_windows_paths_rejected_before_extraction(self):
        dest = self.home / ("深" * max(1, 180 - len(str(self.home))))
        dest.mkdir()
        stages = []
        with self.assertRaisesRegex(ValueError, "パスが長"):
            self.restore(dest, lambda stage, done, total: stages.append(stage))
        self.assertNotIn("extract", stages)
        self.assertEqual(list(dest.iterdir()), [])
        self.assert_originals()

    def test_written_bytes_are_checked_before_publish(self):
        changed = []

        def modify_staged_copy(stage, done, total):
            if stage == "recheck" and not changed:
                text, = self.dest.rglob("*.pdf.txt")
                # Valid UTF-8 with the same size still needs to fail SHA-256 verification.
                text.write_bytes(b"!" + text.read_bytes()[1:])
                changed.append(text)

        with self.assertRaises(ValueError):
            self.restore(progress=modify_staged_copy)
        self.assertTrue(changed)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assert_originals()

    def test_cancellation_cleans_only_staging_files(self):
        sentinel = self.dest / "無関係.txt"
        sentinel.write_bytes(b"keep")
        for phase in ("verify", "extract", "recheck", "scan"):
            self.stop.clear()

            def cancel_at(stage, done, total):
                if stage == phase:
                    self.stop.set()

            with self.subTest(phase=phase), self.assertRaises(Cancelled):
                self.restore(progress=cancel_at)
            self.assertEqual(list(self.dest.iterdir()), [sentinel])
            self.assertEqual(sentinel.read_bytes(), b"keep")
        self.assert_originals()
