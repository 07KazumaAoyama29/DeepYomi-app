"""Offline checks for the Finder launcher. No AppKit calls or real profiles."""
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import server


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch.object(sys, "executable", "/Apps/DeepYomi.app/Contents/MacOS/DeepYomi"))
        self.enterContext(patch("server.os.umask"))
        self.enterContext(patch("ssl.get_default_verify_paths"))
        self.enterContext(patch("sys.stderr", io.StringIO()))
        self.store = self.enterContext(patch("server.Store"))
        self.lab = self.enterContext(patch("server.ReadingLab")).return_value
        self.lab.jobs = {}
        self.create = self.enterContext(patch("server.create_server"))
        self.listener = self.create.return_value.__enter__.return_value
        self.run = self.enterContext(patch("mac_app.run"))
        self.alert = self.enterContext(patch("mac_app.alert"))

    def launch(self, *args):
        with patch.object(sys, "argv", ["DeepYomi", *args]):
            server.main()

    def test_finder_owns_server_until_quit(self):
        def quit_app(url, cleanup, testing):
            self.assertEqual(url, "http://127.0.0.1:8766/")
            self.assertFalse(testing)
            self.lab.shutdown.assert_not_called()
            cleanup()
            self.listener.shutdown.assert_called_once()
            self.lab.shutdown.assert_called_once()

        self.run.side_effect = quit_app
        self.launch()
        self.run.assert_called_once()
        self.listener.serve_forever.assert_called_once()
        self.lab.shutdown.assert_called_once()
        self.create.return_value.__exit__.assert_called_once()

    def test_controlled_smoke_has_temporary_profile(self):
        self.launch("--test-app", "--test-port", "18768")
        self.assertTrue(self.run.call_args.args[2])
        profile = self.store.call_args.args[0].parent
        self.assertNotEqual(profile, server.CONFIG_DIR / "test-18768")
        self.assertFalse(profile.exists())
        self.assertEqual(self.run.call_args.args[0], "http://127.0.0.1:18768/")

    def test_test_app_rejects_unintended_modes(self):
        for args in ([], ["--test-port", "8766"], ["--test-port", "18768", "--no-browser"]):
            with self.assertRaises(SystemExit) as error:
                self.launch("--test-app", *args)
            self.assertEqual(error.exception.code, 2)
        with patch.object(sys, "executable", str(Path.cwd() / "DeepYomi")):
            self.assertFalse(server.is_mac_app())
            with self.assertRaises(SystemExit):
                self.launch("--test-app", "--test-port", "18768")
        self.store.assert_not_called()

    def test_no_browser_and_self_test_skip_appkit(self):
        with patch("sys.stdout", io.StringIO()), patch("bundle_check.check") as check:
            self.launch("--self-test")
            check.assert_called_once()
            self.launch("--no-browser")
        self.run.assert_not_called()
        self.create.return_value.serve_forever.assert_called_once()

    def test_port_conflict_does_not_open_unknown_listener(self):
        self.create.side_effect = OSError("private detail")
        with self.assertRaises(SystemExit):
            self.launch()
        self.run.assert_not_called()
        self.lab.shutdown.assert_called_once()
        self.assertIn("8766", self.alert.call_args.args[1])
        self.assertNotIn("private detail", str(self.alert.call_args))
        self.alert.reset_mock()
        with self.assertRaisesRegex(OSError, "private detail"):
            self.launch("--test-app", "--test-port", "18768")
        self.alert.assert_not_called()

    def test_gui_start_failure_cleans_up_before_alert(self):
        self.run.side_effect = RuntimeError("private detail")
        with self.assertRaises(SystemExit):
            self.launch()
        self.listener.shutdown.assert_called_once()
        self.lab.shutdown.assert_called_once()
        self.alert.assert_called_once()
        self.assertNotIn("private detail", str(self.alert.call_args))
