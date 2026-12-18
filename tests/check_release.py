"""Smoke test an extracted portable directory using a private local profile."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time


def call(action, **data):
    c = HTTPConnection("127.0.0.1", 8766, timeout=5)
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


def smoke(folder):
    executable = folder.resolve() / ("DeepYomi.exe" if os.name == "nt" else "DeepYomi")
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        env = dict(os.environ, LOCALAPPDATA=tmp, HOME=tmp, USERPROFILE=tmp, XDG_CONFIG_HOME=tmp,
                   CODEX_HOME=str(home / ".codex"))
        subprocess.run([str(executable), "--self-test"], env=env, cwd=tmp, check=True, timeout=60)
        for run in range(2):
            with socket.socket() as probe:
                if os.name != "nt":
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(("127.0.0.1", 8766))
            p = subprocess.Popen([str(executable), "--no-browser"], env=env, cwd=tmp,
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
                    call("configure", path=tmp)
                    book = call("saveBook",title="読書テスト",memo="保存と再開")
                else:
                    assert call("book",id=book["id"])["memo"] == "保存と再開"
            finally:
                if p.poll() is None:
                    p.send_signal(signal.SIGTERM if os.name=="nt" else signal.SIGINT)
                p.wait(timeout=10)
        print("Packaged launch, assets, save and restart OK")


if __name__ == "__main__":
    smoke(Path(sys.argv[1]))
