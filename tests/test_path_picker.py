"""No real dialogs or settings changes."""
import ctypes as ct
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import path_picker as picker


class PathPickerTests(unittest.TestCase):
    def test_select_existing_paths_or_cancel(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(picker, "_windows") as dialog, \
                patch.object(picker, "_desktop", dialog):
            folder = Path(tmp) / "読書 データ"
            folder.mkdir()
            archive = folder / "架空.ZIP"
            archive.touch()
            for kind, path in (("library", folder), ("backup", folder), ("zip", archive)):
                dialog.return_value = str(path)
                self.assertEqual(picker.choose_path(kind), str(path))
                dialog.assert_called_with(picker._TITLES[kind], kind == "zip")
            for kind, path in (("backup", archive), ("zip", folder), ("zip", folder / "欠損.zip"),
                               ("library", "relative"), ("library", "a\nb")):
                dialog.return_value = str(path)
                with self.assertRaisesRegex(ValueError, "手入力"):
                    picker.choose_path(kind)
            dialog.return_value = ""
            self.assertEqual(picker.choose_path("library"), "")

    def test_only_fixed_requests_and_one_active_picker(self):
        with patch.object(picker, "_desktop") as dialog, patch.object(picker, "_windows", dialog):
            for kind in ("backup;other", [], None):
                with self.assertRaises(ValueError):
                    picker.choose_path(kind)
            with picker._ACTIVE, self.assertRaisesRegex(ValueError, "すでに"):
                picker.choose_path("backup")
            dialog.assert_not_called()
            dialog.side_effect = OSError("private path")
            with self.assertRaisesRegex(ValueError, "手入力") as error:
                picker.choose_path("zip")
            self.assertNotIn("private", str(error.exception))
            self.assertFalse(picker._ACTIVE.locked())

    def test_windows_dialog_options_and_release(self):
        ole = Mock()
        ole.CoInitializeEx.return_value = ole.CoCreateInstance.return_value = 0
        value = ct.create_unicode_buffer("読書")

        def call(obj, slot, types=(), *args):
            if slot == 5:
                ct.cast(args[-1], ct.POINTER(ct.c_void_p))[0] = ct.addressof(value)

        with patch.object(ct, "WinDLL", return_value=ole, create=True), \
                patch.object(picker, "_call", side_effect=call) as method:
            for archive in (False, True):
                method.reset_mock()
                self.assertEqual(picker._windows("読書", archive), "読書")
                slots = [c.args[1] for c in method.call_args_list]
                self.assertEqual(slots, [9, 17] + ([4] if archive else []) + [3, 20, 5, 2, 2])
                flags = method.call_args_list[0].args[-1]
                self.assertEqual(flags & 0x1020, 0x1000 if archive else 0x20)
            self.assertEqual(ole.CoTaskMemFree.call_count, 2)
            self.assertEqual(ole.CoUninitialize.call_count, 2)
            for exc in (InterruptedError, OSError):
                method.side_effect = [None, None, exc, None]
                if exc is InterruptedError:
                    self.assertEqual(picker._windows("読書", False), "")
                else:
                    with self.assertRaises(OSError):
                        picker._windows("読書", False)
                self.assertEqual(method.call_args.args[1], 2)
            self.assertEqual(ole.CoUninitialize.call_count, 4)

    @patch.object(picker, "clean_env", return_value={})
    @patch.object(subprocess, "run")
    def test_desktop_tools_and_no_display(self, run, env):
        run.return_value = subprocess.CompletedProcess([], 0, "読書 データ\n".encode(), b"")
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(picker._desktop("選択", True), "読書 データ")
            self.assertEqual(run.call_args.args[0][0], "/usr/bin/osascript")
            self.assertIn("choose file", run.call_args.args[0][-1])
        with patch.object(sys, "platform", "linux"), patch.dict(os.environ, DISPLAY="", WAYLAND_DISPLAY=""):
            run.reset_mock()
            with self.assertRaisesRegex(ValueError, "手入力"):
                picker.choose_path("library")
            run.assert_not_called()
            with patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0"), patch.object(os, "access", return_value=True):
                self.assertEqual(picker._desktop("選択", False), "読書 データ")
                self.assertIn("--directory", run.call_args.args[0])
                self.assertNotIn("shell", run.call_args.kwargs)
                run.return_value = subprocess.CompletedProcess([], 1, b"", b"")
                self.assertEqual(picker.choose_path("backup"), "")
                with patch.object(os, "access", side_effect=[False, True]):
                    self.assertEqual(picker.choose_path("zip"), "")
                    self.assertIn("--getopenfilename", run.call_args.args[0])
