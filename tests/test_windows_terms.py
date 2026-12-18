from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import server
import windows_terms as terms


class WindowsTermsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Path(tmp.name)
        self.home = self.app / "profile"
        self.license = self.app / "licenses" / "Python.txt"
        self.license.parent.mkdir()
        self.license.write_bytes(b"Additional Conditions for this Windows binary build")

    def test_no_record_until_accepted_and_reconfirm_after_change(self):
        with patch.object(terms, "_ask", side_effect=[False, True, False, False]) as prompt:
            self.assertFalse(terms.accept(self.home, self.app))
            self.assertFalse(self.home.exists())
            self.assertTrue(terms.accept(self.home, self.app))
            self.assertTrue(terms.accept(self.home, self.app))
            self.assertEqual(prompt.call_count, 2)
            with patch.object(terms, "TERMS", "updated terms"):
                self.assertFalse(terms.accept(self.home, self.app))
            self.license.write_bytes(self.license.read_bytes() + b" (revised)")
            self.assertFalse(terms.accept(self.home, self.app))

    def test_missing_or_incomplete_license(self):
        with patch.object(terms, "_ask") as prompt:
            self.assertFalse(terms.accept(self.home, self.app / "missing"))
            self.license.write_bytes(b"incomplete")
            self.assertFalse(terms.accept(self.home, self.app))
            prompt.assert_not_called()

    def test_decline_stops_all_launch_modes(self):
        for args in ([], ["--no-browser"], ["--test-port", "19430"], ["chat"], ["verify"]):
            with (patch.object(sys, "platform", "win32"), patch.object(sys, "frozen", True, create=True),
                  patch.object(sys, "argv", ["DeepYomi", *args]), patch("server.ReadingLab") as lab,
                  patch.object(terms, "accept", return_value=False) as prompt,
                  patch("server.create_server") as start, patch("server.open_url") as browser,
                  patch("ssl.get_default_verify_paths"), self.assertRaises(SystemExit)):
                server.main()
            prompt.assert_called_once()
            lab.assert_not_called()
            start.assert_not_called()
            browser.assert_not_called()
