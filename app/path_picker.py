"""Local desktop dialogs. Selecting a path never changes the active library."""
from contextlib import ExitStack
import ctypes as ct
import os
from pathlib import Path
import subprocess
import sys
import threading
from uuid import UUID

from codex_bridge import clean_env


_TITLES = {
    "library": "DeepYomi — 読書データの親フォルダを選択",
    "backup": "DeepYomi — バックアップ先のフォルダを選択",
    "restore": "DeepYomi — 復元先の親フォルダを選択",
    "zip": "DeepYomi — バックアップの ZIP を選択",
}
_ACTIVE = threading.Lock()


def _call(obj, slot, types=(), *args):
    """Invoke a Windows COM interface method, with 'this' as the first argument."""
    table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    method = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *types)(table[slot])
    hr = method(obj, *args)
    if hr < 0:
        if hr & 0xffffffff == 0x800704c7:  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
            raise InterruptedError
        raise OSError


def _windows(title, zip_file):
    # IFileOpenDialog supports real Explorer folder selection without Tk or a shell.
    ole = ct.WinDLL("ole32")
    ptr, uint = ct.c_void_p, ct.c_uint
    clsid = UUID("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7").bytes_le
    iid = UUID("d57c7288-d4ad-4768-be02-9d969532d960").bytes_le
    with ExitStack() as cleanup:
        # HTTP requests run on fresh worker threads. Initialize COM on this thread.
        if ole.CoInitializeEx(None, 2) < 0:  # COINIT_APARTMENTTHREADED
            raise OSError
        cleanup.callback(ole.CoUninitialize)
        dialog = ptr()
        if ole.CoCreateInstance(clsid, None, 1, iid, ct.byref(dialog)) < 0:
            raise OSError
        cleanup.callback(_call, dialog, 2)  # IUnknown::Release
        # NOCHANGEDIR, FORCEFILESYSTEM, PATHMUSTEXIST, DONTADDTORECENT
        flags = 0x8 | 0x40 | 0x800 | 0x02000000
        flags |= 0x1000 if zip_file else 0x20  # FILEMUSTEXIST or PICKFOLDERS
        _call(dialog, 9, (uint,), flags)  # SetOptions
        _call(dialog, 17, (ct.c_wchar_p,), title)  # SetTitle
        if zip_file:
            # One COMDLG_FILTERSPEC consists of two consecutive wide string pointers.
            spec = (ct.c_wchar_p * 2)("ZIP (*.zip)", "*.zip")
            _call(dialog, 4, (uint, ptr), 1, spec)  # SetFileTypes
        try:
            _call(dialog, 3, (ptr,), None)  # Show
        except InterruptedError:
            return ""
        item, path = ptr(), ptr()
        _call(dialog, 20, (ct.POINTER(ptr),), ct.byref(item))  # GetResult
        cleanup.callback(_call, item, 2)
        _call(item, 5, (uint, ct.POINTER(ptr)), 0x80058000, ct.byref(path))  # SIGDN_FILESYSPATH
        cleanup.callback(ole.CoTaskMemFree, path)
        return ct.wstring_at(path)


def _desktop(title, zip_file):
    if sys.platform == "darwin":
        # Only fixed prompts are used here. Cancel (-128) is distinct from launch failure.
        command = 'choose file of type {"zip"}' if zip_file else "choose folder"
        script = (f'try\nreturn POSIX path of ({command} with prompt "{title}")\n'
                  'on error number -128\nreturn ""\nend try')
        args = ["/usr/bin/osascript", "-e", script]
    elif sys.platform.startswith("linux") and (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        if os.access("/usr/bin/zenity", os.X_OK):
            args = ["/usr/bin/zenity", "--file-selection", "--title", title,
                    "--file-filter=ZIP | *.zip *.ZIP" if zip_file else "--directory"]
        elif os.access("/usr/bin/kdialog", os.X_OK):
            args = ["/usr/bin/kdialog", "--title", title]
            args.extend(["--getopenfilename", ".", "*.zip *.ZIP"] if zip_file else ["--getexistingdirectory"])
        else:
            raise OSError
    else:
        raise OSError
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                            env=clean_env(), timeout=600)
    if result.returncode == 1 and sys.platform.startswith("linux") and not result.stderr:
        return ""
    if result.returncode:
        raise OSError
    return result.stdout.decode("utf-8").removesuffix("\n")


def choose_path(kind):
    """Return the selected existing path, or an empty string on cancellation."""
    if not isinstance(kind, str) or kind not in _TITLES:
        raise ValueError("選択の種類が正しくありません。")
    if not _ACTIVE.acquire(blocking=False):
        raise ValueError("選択画面がすでに開いています。")
    try:
        picker = _windows if sys.platform == "win32" else _desktop
        value = picker(_TITLES[kind], kind == "zip")
        if not value:
            return ""
        path = Path(value)
        if (not path.is_absolute() or value.startswith(("\\\\", "//"))
                or any(ch in value for ch in "\r\n\0")):
            raise ValueError
        if kind == "zip":
            if path.suffix.lower() != ".zip" or not path.is_file():
                raise ValueError
        elif not path.is_dir():
            raise ValueError
        return str(path)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("選択できませんでした。端末内の絶対パスを手入力してください。") from None
    finally:
        _ACTIVE.release()
