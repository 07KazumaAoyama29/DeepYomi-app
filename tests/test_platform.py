import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from app_paths import config_dir
from desktop_browser import open_url


class PlatformTest(unittest.TestCase):
    def test_reader_rejects_second_instance_including_previous_preview(self):
        from server import Handler, create_server
        from loopback import LoopbackServer
        # The public preview used HTTPServer's default address reuse policy.
        with LoopbackServer(0, Handler) as old:
            port = old.server_port
            with self.assertRaises(OSError), create_server(None, port):
                self.fail("Two readers are listening on the same port")
        with create_server(None, port):
            with self.assertRaises(OSError), LoopbackServer(port, Handler):
                self.fail("A previous preview can start over an active reader")
            with self.assertRaises(OSError), create_server(None, port):
                self.fail("A second reader can use the same port")

    def test_separate_port_uses_separate_config_and_loopback_url(self):
        import server
        from io import StringIO
        for args, port, home in [
                ([], 8766, server.CONFIG_DIR),
                (["--test-port", "19991"], 19991, server.CONFIG_DIR / "test-19991")]:
            with (patch.object(sys, "argv", ["DeepYomi", *args]),
                  patch("server.Store") as store, patch("server.ReadingLab") as lab,
                  patch("server.create_server") as create, patch("server.threading.Thread") as launch,
                  patch("sys.stdout", StringIO()), patch("server.os.umask")):
                lab.return_value.jobs = {}
                server.main()
                store.assert_called_once_with(home / "location.json")
                create.assert_called_once_with(lab.return_value, port)
                self.assertEqual(launch.call_args.kwargs["args"], (f"http://127.0.0.1:{port}/",))
        for value in ("0","8766","65536"):
            with (patch.object(sys, "argv", ["DeepYomi","--test-port",value]),
                  patch("sys.stderr", StringIO()), self.assertRaises(SystemExit) as err):
                server.main()
            self.assertEqual(err.exception.code, 2)

    def test_settings_by_platform(self):
        home = Path.cwd() / "テスト ユーザー"
        env = {"LOCALAPPDATA": str(home / "Local"), "XDG_CONFIG_HOME": str(home / "settings")}
        self.assertEqual(config_dir("win32", home, env), home / "Local/DeepYomi")
        self.assertEqual(config_dir("darwin", home, env), home / "Library/Application Support/DeepYomi")
        self.assertEqual(config_dir("linux", home, env), home / "settings/DeepYomi")
        for env in ({}, {"XDG_CONFIG_HOME": "relative"}):
            self.assertEqual(config_dir("linux", home, env), home / ".config/DeepYomi")

    def test_headless_linux(self):
        with (patch.object(sys, "platform", "linux"),
              patch.dict(os.environ, DISPLAY="", WAYLAND_DISPLAY=""),
              patch("webbrowser.open") as launch):
            self.assertFalse(open_url("http://127.0.0.1:8766/"))
            launch.assert_not_called()

    def test_mac_browser(self):
        with patch.object(sys, "platform", "darwin"), patch("webbrowser.open",return_value=True) as launch:
            self.assertTrue(open_url("http://127.0.0.1:8766/"))
            launch.assert_called_once_with("http://127.0.0.1:8766/")
