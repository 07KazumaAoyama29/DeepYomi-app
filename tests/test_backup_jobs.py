"""Exercise the reader's backup actions without user data, AI or desktop dialogs."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from reading import ReadingLab
from storage import Store
from test_preview_upgrade import snapshot, unpack_preview
from test_reading import Fake


class BackupJobTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name).resolve()
        self.root = unpack_preview(self.parent)
        self.dest = self.parent / "保存先"
        self.dest.mkdir()
        self.config = self.parent / "settings" / "location.json"
        self.lab = ReadingLab(Store(self.config), Fake())
        self.addCleanup(self.lab.shutdown)
        self.lab.store.configure(str(self.parent))

    def start(self, kind, target=None, **options):
        return self.lab.dispatch("backupStart", dict(kind=kind, parent=str(self.parent),
                                                      target=str(target or self.dest), **options))

    def result(self, job):
        self.lab.backup.worker.join(5)
        state = self.lab.dispatch("backupState", dict(id=job["id"]))
        self.assertFalse(state["running"])
        return state

    def test_scan_create_verify_and_remember_on_restart(self):
        before = snapshot(self.root)
        self.assertEqual(self.result(self.start("scan"))["report"]["healthy"], 2)
        self.assertTrue(self.result(self.start("estimate"))["estimate"]["required"])
        state = self.result(self.start("create"))
        saved = state["archive"]
        self.assertEqual(self.result(self.start("verify", saved["path"]))["archive"], saved)
        reopened = ReadingLab(Store(self.config), Fake())
        self.assertEqual(reopened.status()["lastBackup"]["path"], saved["path"])
        reopened.store.configure(str(self.dest))
        self.assertIsNone(reopened.status()["lastBackup"])
        self.assertEqual(before, snapshot(self.root))
        self.assertEqual(self.lab.ai.calls, [])

    def test_missing_file_stops_create_and_does_not_replace_receipt(self):
        first = self.result(self.start("create"))["last"]
        before = snapshot(self.dest)
        (self.root / "library" / "空の観察" / "output.md").rename(self.parent / "held")
        state = self.result(self.start("create"))
        self.assertNotIn("archive", state)
        self.assertEqual(state["report"]["issues"][0]["file"], "output.md")
        self.assertEqual(self.lab.status()["lastBackup"], first)
        self.assertEqual(snapshot(self.dest), before)

    def restore(self, path):
        preview = self.result(self.start("restorePreview", path))
        self.assertEqual(preview["preview"]["books"], 2)
        with self.assertRaisesRegex(ValueError, "もう一度"):
            self.start("restore", path, previewId="old", destination=str(self.parent))
        with self.assertRaisesRegex(ValueError, "もう一度"):
            self.start("restore", path+"x", previewId=preview["id"], destination=str(self.parent))
        state = self.result(self.start("restore", path, previewId=preview["id"], destination=str(self.parent)))
        self.assertIn("restored", state)
        return state

    def test_restore_keeps_original_until_switch_and_invalidates_old_tabs(self):
        original = snapshot(self.root)
        config = self.config.read_bytes()
        old = self.lab.status()["libraryView"]
        state = self.restore(self.result(self.start("create"))["archive"]["path"])
        self.assertEqual(self.config.read_bytes(), config)
        self.assertEqual(self.lab.store.path, str(self.parent))
        with self.assertRaisesRegex(ValueError, "復元結果"):
            self.lab.dispatch("useRestored", dict(id="old"))
        self.lab.pending = 1
        with self.assertRaisesRegex(ValueError, "AI"):
            self.lab.dispatch("useRestored", dict(id=state["id"]))
        self.lab.pending = 0
        status = self.lab.dispatch("useRestored", dict(id=state["id"], expectedLibrary=old))
        self.assertNotEqual(old, status["libraryView"])
        self.assertEqual(status["path"], state["restored"]["parent"])
        self.assertIsNone(status["lastBackup"])
        self.assertEqual(Store(self.config).path, status["path"])
        for action in ("saveBook", "save", "send", "configure", "backupStart"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "別の画面"):
                self.lab.dispatch(action, dict(expectedLibrary=old))
        self.assertEqual(snapshot(self.root), original)
        self.assertEqual(self.lab.ai.calls, [])

    def test_first_run_restore_does_not_require_existing_library(self):
        path = self.result(self.start("create"))["archive"]["path"]
        config = self.parent / "fresh" / "location.json"
        self.lab = ReadingLab(Store(config), Fake())
        self.addCleanup(self.lab.shutdown)
        state = self.restore(path)
        self.assertFalse(config.exists())
        status = self.lab.dispatch("useRestored", dict(id=state["id"]))
        self.assertEqual(len(status["books"]), 2)
        self.assertEqual(Store(config).path, state["restored"]["parent"])
        self.assertEqual(self.lab.ai.calls, [])

    def test_switch_does_not_create_empty_library_if_copy_disappears(self):
        state = self.restore(self.result(self.start("create"))["archive"]["path"])
        root = Path(state["restored"]["parent"]) / "DeepYomiData"
        root.rename(self.parent / "moved")
        with self.assertRaisesRegex(ValueError, "見つかりません"):
            self.lab.dispatch("useRestored", dict(id=state["id"]))
        self.assertFalse(root.exists())
        self.assertEqual(Store(self.config).path, str(self.parent))

    def test_cancel_and_lock_out_writers_in_other_tabs(self):
        entered, resume = threading.Event(), threading.Event()

        def pause(parent, *, checkpoint, progress):
            entered.set()
            resume.wait(5)
            checkpoint()
            self.fail("Not cancelled")

        with patch("backup_jobs.inspect_library", side_effect=pause):
            job = self.start("create")
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.lab.dispatch("status", {})["backupJob"]["id"], job["id"])
                for action in ("save","configure","send","book","saveBook","generate","provider","backupStart"):
                    with self.subTest(action=action), self.assertRaisesRegex(ValueError,"処理中"):
                        self.lab.dispatch(action, {})
                with self.assertRaises(ValueError):
                    self.lab.dispatch("backupCancel", dict(id="old"))
                self.lab.dispatch("backupCancel", dict(id=job["id"]))
            finally:
                resume.set()
            self.assertTrue(self.result(job)["cancelled"])
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertIsNone(self.lab.status()["lastBackup"])
        self.assertEqual(self.result(self.start("scan"))["report"]["healthy"], 2)

    def test_stale_path_and_active_ai_rejected(self):
        with self.assertRaisesRegex(ValueError, "保存先"):
            self.lab.dispatch("backupStart", dict(kind="create", parent="old", target=str(self.dest)))
        self.lab.pending = 1
        with self.assertRaisesRegex(ValueError, "AI"):
            self.start("scan")
        self.lab.pending = 0
        self.lab.jobs["active"] = threading.Event()
        with self.assertRaisesRegex(ValueError, "AI"):
            self.start("create")

    def test_select_does_not_apply_path_and_verify_is_independent(self):
        archive = self.result(self.start("create"))["archive"]
        with patch("reading.choose_path", return_value=str(self.dest)):
            result = self.lab.dispatch("choosePath", dict(kind="library"))
        self.assertEqual(result["path"], str(self.dest))
        self.assertEqual(self.lab.store.path, str(self.parent))
        self.assertFalse((self.dest / "DeepYomiData").exists())
        self.root.rename(self.parent / "offline")
        self.assertEqual(self.result(self.start("verify", archive["path"]))["archive"], archive)
        self.assertFalse(self.root.exists())

    def test_unavailable_drive_on_restart_does_not_change_saved_location(self):
        original = snapshot(self.root)
        config = self.config.read_bytes()
        detached = self.parent / "offline"
        self.root.rename(detached)
        reopened = ReadingLab(Store(self.config), Fake())
        self.addCleanup(reopened.shutdown)
        state = reopened.dispatch("status", {})
        self.assertTrue(state["errorMessage"])
        self.assertEqual(state["path"], str(self.parent))
        with self.assertRaises(ValueError):
            reopened.dispatch("configure", dict(path=str(self.parent)))
        with self.assertRaises(ValueError):
            reopened.dispatch("backupStart", dict(kind="scan", parent=str(self.parent)))
        self.assertFalse(self.root.exists())
        self.assertEqual(self.config.read_bytes(), config)
        detached.rename(self.root)
        state = reopened.dispatch("status", {})
        self.assertFalse(state["errorMessage"])
        self.assertEqual(len(state["books"]), 2)
        self.assertEqual(snapshot(self.root), original)
