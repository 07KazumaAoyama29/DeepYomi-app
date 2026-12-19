"""Smoke test an extracted portable directory using a private local profile."""
from http.client import HTTPConnection
from functools import partial
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time


def request(port, action, /, **data):
    c = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        if action.startswith("/"):
            c.request("GET", action)
        else:
            c.request("POST", "/api/" + action, json.dumps(data).encode(),
                      {"X-ReadingLab":"1", "Content-Type":"application/json"})
        response = c.getresponse()
        raw = response.read()
        if response.status != 200:
            raise RuntimeError((action, response.status, raw[:120]))
        return raw if action.startswith("/") else json.loads(raw)
    finally:
        c.close()


def smoke(folder, browser_check=None):
    launcher = {"win32": "DeepYomi.exe", "darwin": "DeepYomi.command"}.get(sys.platform, "DeepYomi")
    if sys.platform == "darwin" and (folder / "DeepYomi.app").is_dir():
        launcher = "DeepYomi.app/Contents/MacOS/DeepYomi"
    executable = folder.resolve() / launcher
    with tempfile.TemporaryDirectory(prefix="読書テスト ") as tmp:
        home = Path(tmp)
        env = dict(os.environ, LOCALAPPDATA=tmp, HOME=tmp, USERPROFILE=tmp, XDG_CONFIG_HOME=tmp,
                   CODEX_HOME=str(home / ".codex"))
        if os.name == "nt":
            windows = os.environ["SystemRoot"]
            env["PATH"] = os.pathsep.join([os.path.join(windows, "System32"), windows])
        for key in ("PYTHONPATH","PYTHONHOME","DEEPYOMI_CODEX","OPENAI_API_KEY","ANTHROPIC_API_KEY",
                    "LD_LIBRARY_PATH","LD_PRELOAD","DYLD_LIBRARY_PATH","DYLD_FALLBACK_LIBRARY_PATH"):
            env.pop(key, None)
        result = subprocess.run([str(executable), "--self-test"], env=env, cwd=tmp, check=True, timeout=60,
                                stdout=subprocess.PIPE, text=True)
        print(result.stdout, end="")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        call = partial(request, port)
        if os.name == "nt":
            # Only the smoke test's disposable profile has a simulated prior choice.
            # Never create acceptance records for the user's own profile.
            from unittest.mock import patch
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
            import windows_terms
            profile = home / "DeepYomi" / f"test-{port}"
            with patch.object(windows_terms, "_ask", return_value=True):
                if not windows_terms.accept(profile, executable.parent):
                    raise RuntimeError("Windows license missing or incomplete")
        for run in range(2):
            p = subprocess.Popen([str(executable), "--no-browser", "--test-port", str(port)], env=env, cwd=tmp,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                deadline = time.monotonic() + 30
                while p.poll() is None and time.monotonic() < deadline:
                    try:
                        page = call("/")
                        break
                    except ConnectionRefusedError:
                        time.sleep(.2)
                else:
                    raise RuntimeError("Server did not start")
                assert b"DeepYomi" in page and b"gemini" not in page.lower()
                assert b"setupProviders" in call("/providers.js")
                state = call("status")
                assert state["provider"] == "chatgpt" and not state["connection"]["pending"]
                assert not state["ai"] and not state["errorMessage"]
                if run == 0:
                    assert not state["path"]
                    data = home / "読書 データ"
                    data.mkdir()
                    call("configure", path=str(data))
                    book = call("saveBook",title="読書テスト",memo="保存と再開")
                    call("add", id=book["id"], title="どんな問いか？", expectedProvider="chatgpt")
                    call("saveChatInstructions", previous="", text="原文を区別")
                    saved = call("save",id=book["id"],revision=book["revision"],output="初稿")
                    call("save",id=book["id"],revision=saved["revision"],output="第二稿")
                    call("saveReflection",id=book["id"],revision=0,workRating=4,experienceRating=5,impression="感想")
                else:
                    assert Path(state["path"]).samefile(data) and len(state["books"]) == 1
                    restored = call("book",id=book["id"])
                    assert restored["memo"] == "保存と再開" and restored["output"] == "第二稿"
                    assert restored["topics"][0]["title"] == "どんな問いか？"
                    assert restored["reflection"]["experienceRating"] == 5
                    assert call("chatInstructions")["text"] == "原文を区別"
                    assert call("preview",id=book["id"],backup=saved["revision"])["output"] == "初稿"
                    if browser_check:
                        browser_check(port, home, data, book["id"])
            finally:
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM if os.name=="nt" else signal.SIGINT)
                p.wait(timeout=10)
        print("Packaged launch, assets, save and restart OK")
        return result.stdout


if __name__ == "__main__":
    smoke(Path(sys.argv[1]))
