"""One cancellable, local job per reader. ReadingLab holds the lock when dispatching."""
from pathlib import Path
import threading
import uuid

from backup_archive import Cancelled, create_backup, estimate, verify_backup
from library_check import inspect_library
from restore_archive import preview_restore, restore_backup
from storage import _child, _load_json, _write_json


class _NeedsReview(Exception):
    def __init__(self, report):
        self.report = report


class BackupJobs:
    def __init__(self, store, lock):
        self.store, self.lock = store, lock
        self.worker = None
        self.cancel = threading.Event()
        self.state = {}

    @property
    def busy(self):
        return self.state.get("running", False)

    def require_idle(self):
        if self.busy:
            raise ValueError("点検・バックアップ・復元の処理中です。完了後にもう一度お試しください。")

    def _receipt(self):
        return _child(self.store.config.parent, "last-backup.json")

    def last(self):
        if not self.store.path:
            return None
        try:
            value = _load_json(self._receipt())
            if (isinstance(value, dict) and value.get("library") == self.store._identity
                    and value.get("parent") == self.store.path
                    and all(isinstance(value.get(k), str) for k in ("created", "path"))):
                return dict(created=value["created"], path=value["path"], folder=str(Path(value["path"]).parent))
        except (OSError, ValueError, RecursionError):
            pass  # A missing receipt never invalidates the backup itself.
        return None

    def start(self, data):
        self.require_idle()
        kind = data.get("kind")
        if kind not in ("scan", "estimate", "create", "verify", "restorePreview", "restore"):
            raise ValueError("点検・バックアップの操作を確認してください。")
        if kind in ("scan", "estimate", "create"):
            if not self.store.path or data.get("parent") != self.store.path:
                raise ValueError("現在の読書データの保存先を確認してください。")
            self.store._library()  # Refuse a swapped, missing or unsupported library.
        target = data.get("target", "")
        if kind != "scan" and (not isinstance(target, str) or not target.strip()):
            raise ValueError("フォルダまたは ZIP の絶対パスを指定してください。")
        # Only the most recent completed preview may authorize extraction. The
        # browser never supplies the expected digest or a path to activate.
        destination, token = None, None
        if kind == "restore":
            preview = self.state.get("preview")
            if (not preview or data.get("previewId") != self.state["id"]
                    or target != self.state["target"]):
                raise ValueError("復元する ZIP の内容をもう一度確認してください。")
            destination = data.get("destination")
            if not isinstance(destination, str) or not destination.strip():
                raise ValueError("復元先のフォルダを選択してください。")
            token = preview["token"]
        self.cancel = threading.Event()
        self.state = dict(id=uuid.uuid4().hex, kind=kind, running=True, stage="prepare", done=0, total=0)
        if kind in ("estimate", "restorePreview", "restore"):
            self.state["target"] = target
        self.worker = threading.Thread(target=self._run, args=(kind, target, destination, token),
                                       name="DeepYomi-backup", daemon=False)
        try:
            self.worker.start()
        except RuntimeError:
            self.state = {}
            raise ValueError("処理を開始できませんでした。") from None
        return self.state.copy()

    def poll(self, job_id, stop=False):
        if not job_id or job_id != self.state.get("id"):
            raise ValueError("別の処理に切り替わりました。設定を開き直してください。")
        if stop and self.busy:
            self.cancel.set()
        return self.state.copy()

    def activate(self, job_id):
        self.require_idle()
        restored = self.state.get("restored")
        if not restored or job_id != self.state["id"]:
            raise ValueError("復元結果を確認できません。保存先を再指定してください。")
        self.store.configure(restored["parent"], expected_identity=restored["identity"])
        self.state = {}

    def _progress(self, stage, done, total):
        with self.lock:
            self.state.update(stage=stage, done=done, total=total)

    def _checkpoint(self):
        if self.cancel.is_set():
            raise Cancelled()

    def _execute(self, kind, target, destination, token):
        parent = self.store.path
        if kind == "restorePreview":
            return dict(preview=preview_restore(target, self._progress, self.cancel))
        if kind == "restore":
            return dict(restored=restore_backup(target, destination, token, self._progress, self.cancel))
        if kind == "verify":
            return dict(archive=verify_backup(target, self._progress, self.cancel))
        if kind == "estimate":
            size = estimate(parent, target, self._progress, self.cancel)
            self._checkpoint()
            return dict(estimate=size)

        def inspect():
            self.store._library()
            report = inspect_library(parent, checkpoint=self._checkpoint, progress=self._progress)
            self._checkpoint()
            if report["issues"]:
                raise _NeedsReview(report)
            return report

        if kind == "scan":
            return dict(report=inspect())
        result = create_backup(parent, target, self._progress, self.cancel, preflight=inspect)
        receipt = dict(library=self.store._identity, parent=parent, path=result["path"], created=result["created"])
        try:
            _write_json(self._receipt(), receipt)
        except (OSError, ValueError):
            return dict(archive=result, warning="ZIP は照合済みですが、前回の作成日時を設定に記録できませんでした。")
        return dict(archive=result, last=self.last())

    def _run(self, kind, target, destination, token):
        try:
            outcome = self._execute(kind, target, destination, token)
        except Cancelled:
            outcome = dict(cancelled=True)
        except _NeedsReview as exc:
            outcome = dict(report=exc.report)
        except (UnicodeError, OSError):
            outcome = dict(failure="読み書きできません。ファイルの場所・アクセス権・空き容量を確認してください。")
        except ValueError as exc:
            outcome = dict(failure=str(exc) or "保存データの形式を確認してください。")
        except Exception:
            outcome = dict(failure="処理を完了できませんでした。保存先とファイルを確認してください。")
        with self.lock:
            self.state.update(running=False, **outcome)
