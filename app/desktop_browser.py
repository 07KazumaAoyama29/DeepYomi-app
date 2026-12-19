"""Launch the system browser without loading the Linux bundle's libraries into it."""
import os
import shutil
import subprocess
import sys
import threading
import webbrowser

from codex_bridge import clean_env


def open_url(url):
    if sys.platform.startswith("linux"):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return False
        env = clean_env()
        opener = shutil.which("xdg-open", path=env["PATH"])
        if opener:
            proc = subprocess.Popen([opener, url], env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
            threading.Thread(target=proc.wait, daemon=True).start()
            return True
    return webbrowser.open(url)
