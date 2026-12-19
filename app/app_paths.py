"""Per-user settings, separate from the folder chosen for reading material."""
import os
from pathlib import Path
import sys


def config_dir(platform, home, env):
    if platform == "win32":
        return Path(env.get("LOCALAPPDATA") or home) / "DeepYomi"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "DeepYomi"
    base = Path(env.get("XDG_CONFIG_HOME") or ".")
    return (base if base.is_absolute() else home / ".config") / "DeepYomi"


CONFIG_DIR = config_dir(sys.platform, Path.home(), os.environ)
