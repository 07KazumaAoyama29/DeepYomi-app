"""Kill only a disposable writer, while its destination file is still open."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from backup_archive import verify_backup
from backup_jobs import BackupJobs
from storage import Store
from test_preview_upgrade import snapshot, unpack_preview


def _job(jobs, kind, target, **options):
    job = jobs.start(dict(kind=kind, parent=jobs.store.path, target=str(target), **options))
    jobs.worker.join()
    state = jobs.poll(job["id"])
    if state.get("failure"):
        raise AssertionError(state["failure"])
    return state


def _writer(stage):
    # Always launched with a separate temporary working directory and profile.
    home = Path.cwd()
    jobs = BackupJobs(Store(home / "settings" / "location.json"), threading.RLock())
    dest = home / "out"

    def progress(current, done, total):
        if current == stage and 1024**2 <= done < total:
            (home / "writing").touch()
            threading.Event().wait(40)
            raise AssertionError("The parent did not interrupt the writer")

    jobs._progress = progress
    if stage == "copy":
        _job(jobs, "create", dest)
    else:
        archive = jobs.last()["path"]
        preview = _job(jobs, "restorePreview", archive)
        _job(jobs, "restore", archive, previewId=preview["id"], destination=str(home))


class BackupInterruptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.data = unpack_preview(self.home)
        # Ensure both stages write a full block before reaching EOF.
        extra = self.data / "library" / "空の観察" / "attachments" / ("a" * 32 + ".txt")
        extra.write_bytes(b"x" * (2 * 1024**2))
        self.original = snapshot(self.data)
        self.dest = self.home / "out"
        self.dest.mkdir()
        self.config = self.home / "settings" / "location.json"
        store = Store(self.config)
        store.configure(str(self.home))
        jobs = BackupJobs(store, threading.RLock())
        self.archive = Path(_job(jobs, "create", self.dest)["archive"]["path"])
        self.contents = self.archive.read_bytes()
        self.settings = snapshot(self.config.parent)

    def interrupt(self, stage):
        tests = Path(__file__).resolve().parent
        runtime = {"SYSTEMROOT", "WINDIR", "PATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"}
        env = {k: v for k, v in os.environ.items() if k.upper() in runtime}
        for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_CONFIG_HOME", "TMP", "TEMP", "TMPDIR"):
            env[key] = str(self.home)
        env["PYTHONPATH"] = os.pathsep.join(map(str, [tests, tests.parent / "app"]))
        command = [sys.executable, "-B", "-X", "utf8", "-c",
                   "import sys, test_backup_interrupt as t; t._writer(sys.argv[1])", stage]
        with subprocess.Popen(command, env=env, cwd=self.home, stderr=subprocess.PIPE) as writer:
            try:
                deadline = time.monotonic() + 20
                while not (self.home / "writing").exists():
                    if writer.poll() is not None:
                        self.fail(writer.stderr.read().decode("utf-8", "replace"))
                    if time.monotonic() > deadline:
                        self.fail("Writer never reached " + stage)
                    time.sleep(.02)
                self.assertIsNone(writer.poll())
            finally:
                if writer.poll() is None:
                    writer.kill()
                writer.wait(timeout=10)

        self.assertEqual(snapshot(self.config.parent), self.settings)
        self.assertEqual(list(self.dest.glob("*.zip")), [self.archive])
        self.assertEqual(list(self.home.glob("DeepYomi-Restored-*")), [])
        jobs = BackupJobs(Store(self.config), threading.RLock())
        self.assertEqual(jobs.store.path, str(self.home))
        self.assertEqual(jobs.last()["path"], str(self.archive))
        self.assertEqual(_job(jobs, "scan", "")["report"]["healthy"], 2)
        _job(jobs, "verify", self.archive)
        return jobs

    def test_kill_during_backup_then_retry(self):
        jobs = self.interrupt("copy")
        partial, = self.dest.glob("*.partial")
        self.assertTrue(partial.stat().st_size)
        with self.assertRaises(ValueError):
            verify_backup(partial, lambda *_: None, None)
        new = Path(_job(jobs, "create", self.dest)["archive"]["path"])
        self.assertNotEqual(new, self.archive)
        _job(jobs, "verify", new)
        self.assertEqual(self.archive.read_bytes(), self.contents)
        self.assertEqual(snapshot(self.data), self.original)

    def test_kill_during_restore_then_retry(self):
        jobs = self.interrupt("extract")
        stage, = self.home.glob(".DeepYomi-restore-*")
        self.assertTrue((stage / "DeepYomiData" / "format.json").is_file())
        with self.assertRaises(ValueError):
            jobs.store.configure(str(stage))
        preview = _job(jobs, "restorePreview", self.archive)
        state = _job(jobs, "restore", self.archive, previewId=preview["id"], destination=str(self.home))
        self.assertEqual(state["restored"]["report"]["healthy"], 2)
        self.assertEqual(snapshot(self.config.parent), self.settings)
        self.assertEqual(self.archive.read_bytes(), self.contents)
        self.assertEqual(snapshot(self.data), self.original)
