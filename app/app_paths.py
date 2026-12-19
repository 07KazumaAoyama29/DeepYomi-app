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


def app_version():
    """Use the same bundled VERSION for the settings screen and backup manifest."""
    file = Path(__file__).with_name("VERSION")
    if not file.exists() and getattr(sys, "frozen", False):
        file = Path(sys.executable).with_name("VERSION")
    try:
        return file.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        # Keep the library and recovery tools accessible in an incomplete install.
        return ""
