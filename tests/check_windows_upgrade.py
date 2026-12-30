r"""Run on Windows with two trusted ZIPs, preview.2, .4 or .5 first, then the local candidate.

    .venv\Scripts\python.exe -B -X utf8 tests/check_windows_upgrade.py OLD.zip NEW.zip

The old reader adds a real book to the synthetic preview library. Its other two
books include historical AI replies. No account, credentials or AI calls needed.
"""
from contextlib import contextmanager
from functools import partial
from hashlib import file_digest
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch
from zipfile import ZipFile

from check_release import request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from test_preview_upgrade import snapshot, unpack_preview
from test_storage import pdf, picture
import windows_terms


PREVIEW_2 = "cbc8a2a5409edf6094377e77e1ec0bade49cc1e2157cb103db63d15270a68e5d"
PREVIEW_4 = "5a2e94f92bf84f3cc23f93c2d8ff92881d95a13c22e86739fe6a0962d6901845"
PREVIEW_5 = "39548a98347346a7182c696d8b46916ada8436a86d5eae44d55073d1bdcad81d"


def extract(path, folder, *expected):
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() not in expected:
            raise ValueError(f"ZIP checksum mismatch: {path.name}")
        stream.seek(0)
        with ZipFile(stream) as archive:
            archive.extractall(folder)
    return folder / "DeepYomi" / "DeepYomi.exe"


def backup(call, kind, target, **options):
    state = call("backupStart", kind=kind, target=str(target), **options)
    deadline = time.monotonic() + 30
    while state["running"]:
        if time.monotonic() > deadline:
            raise TimeoutError(kind)
        time.sleep(.05)
        state = call("backupState", id=state["id"])
    assert not state.get("failure") and not state.get("cancelled"), state
    return state


def check(home, old, new):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    call = partial(request, port)
    profile = home / "DeepYomi" / f"test-{port}"
    # Simulate prior consent only for this disposable test profile.
    with patch.object(windows_terms, "_ask", return_value=True):
        assert windows_terms.accept(profile, old.parent)
    system = os.environ["SystemRoot"]
    env = dict(SystemRoot=system, WINDIR=system, PATH=os.pathsep.join([str(Path(system) / "System32"), system]),
               TEMP=str(home), TMP=str(home), HOME=str(home), LOCALAPPDATA=str(home), APPDATA=str(home),
               USERPROFILE=str(home), CODEX_HOME=str(home / ".codex"))
    options = dict(cwd=home, env=env, creationflags=subprocess.CREATE_NO_WINDOW)
    args = ["--no-browser", "--test-port", str(port)]

    @contextmanager
    def reader(executable):
        proc = subprocess.Popen([executable, *args], **options)
        try:
            deadline = time.monotonic() + 30
            while proc.poll() is None and time.monotonic() < deadline:
                try:
                    state = call("status")
                    break
                except ConnectionRefusedError:
                    time.sleep(.1)
            else:
                raise RuntimeError("Reader failed to start")
            assert not state["ai"] and not state["errorMessage"]
            if executable == new:
                assert state["appVersion"] == (new.parent / "VERSION").read_text("utf-8").strip()
            yield state
        finally:
            if proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=10)

    data = home / "読書 データ"
    data.mkdir()
    root = unpack_preview(data)
    with reader(old) as start:
        assert not start["path"] and start["provider"] == "chatgpt"
        call("configure", path=str(data))
        item = call("saveBook", title="雲の色", memo="空の高さは？", files=[pdf(), picture("PNG")],
                    cover=picture("JPEG"))
        bid = item["id"]
        call("add", id=bid, title="色は変わる？", expectedProvider="chatgpt")
        first = call("save", id=bid, revision=item["revision"], output="初稿")
        call("save", id=bid, revision=first["revision"], output="第二稿")
        call("saveReflection", id=bid, revision=0, workRating=4, experienceRating=5, impression="青い空")
        call("saveChatInstructions", previous="", text="根拠を示す")
        # Selecting a provider persists the choice only. Do not connect or pass a key.
        call("provider", action="select", provider="claude", expectedProvider="chatgpt")
        old_books = {b["id"]: call("book", id=b["id"]) for b in call("status")["books"]}
        cover = call("/cover/" + bid)
        assert len(old_books) == 3 and len(old_books[bid]["attachments"]) == 2 and cover
        before = snapshot(root)
        # A busy reader port must cause a prompt exit, even if the first
        # process predates the exclusive Windows bind.
        result = subprocess.run([new, *args], **options, capture_output=True, timeout=10)
        assert result.returncode != 0 and f"127.0.0.1:{port}".encode() in result.stderr, result
        assert call("book", id=bid) == old_books[bid] and snapshot(root) == before
        print("Concurrent launch rejected, old reader still available")
    rollback = home / "更新前"
    shutil.copytree(root, rollback / root.name)

    def history(record):
        return [{k: v for k, v in topic.items() if k not in ("session", "seen")} for topic in record["topics"]]

    def verify(state, path, output):
        assert Path(state["path"]).samefile(path) and len(state["books"]) == len(old_books)
        assert state["provider"] == "claude" and not state["ai"]
        assert call("chatInstructions")["text"] == "根拠を示す"
        assert call("/cover/" + bid) == cover
        assert call("preview", id=bid, backup=first["revision"])["output"] == "初稿"
        for key, prior in old_books.items():
            book = call("book", id=key)
            for field in ("title", "memo", "attachments", "reflection", "links"):
                assert book[field] == prior[field], field
            assert book["output"] == (output if key == bid else prior["output"])
            assert history(book) == history(prior)

    updated = "第二稿\n新版で追記"
    with reader(new) as state:
        verify(state, data, "第二稿")
        assert snapshot(root) == before
        call("save", id=bid, revision=old_books[bid]["revision"], output=updated)
    with reader(new) as state:
        verify(state, data, updated)
        after = snapshot(root)
        archive = backup(call, "create", home, parent=str(data))["archive"]["path"]
        preview = backup(call, "restorePreview", archive)
        restored = backup(call, "restore", archive, previewId=preview["id"], destination=str(home))
        folder = Path(restored["restored"]["parent"])
        assert folder.parent == home and folder.name.startswith("DeepYomi-Restored-")
        assert Path(call("status")["path"]).samefile(data)
        verify(call("useRestored", id=restored["id"]), folder, updated)
    with reader(new) as state:
        verify(state, folder, updated)
        assert snapshot(root) == after
    print("Upgrade, settings, history, attachments, editing, restart and restored copy OK")
    # Follow the user guide. Keep the last selected path and switch to a
    # working copy of the pre-update snapshot before opening a book.
    working = home / "旧版用"
    shutil.copytree(rollback, working)
    restored_files = snapshot(folder)
    with reader(old) as state:
        assert Path(state["path"]).samefile(folder)
        verify(call("configure", path=str(working)), working, "第二稿")
        assert snapshot(folder) == restored_files
        assert snapshot(rollback / root.name) == before and snapshot(root) == after
    print("Rollback from untouched pre-update copy OK")


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) != 3 or not __debug__:
        sys.exit("Use Windows without -O, passing preview.2, .4 or .5 and candidate ZIP paths")
    old, candidate = map(Path, sys.argv[1:])
    digest = Path(str(candidate) + ".sha256").read_text("ascii").split()[0]
    with tempfile.TemporaryDirectory(prefix="DY-") as tmp:
        base = Path(tmp).resolve()
        check(base, extract(old, base / "old", PREVIEW_2, PREVIEW_4, PREVIEW_5), extract(candidate, base / "new", digest))
