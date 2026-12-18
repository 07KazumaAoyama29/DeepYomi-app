"""Offline checks for the release notices, without running PyInstaller."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build_release


class ReleaseNoticesTest(unittest.TestCase):
    def test_notices_keep_vendored_licenses_and_declared_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "LICENSE.txt").write_text("Python license", encoding="utf-8")
            env, app = base / "env", base / "app"
            app.mkdir()
            paths = [
                Path("a.dist-info/licenses/LICENSE"),
                Path("a.dist-info/licenses/ACKNOWLEDGMENTS"),
                Path("a/_vendor/b.dist-info/licenses/LICENSE"),
                Path("a/_vendor/c.dist-info/licenses/LICENSE"),
                Path("a/licenses/__init__.py"),
                Path("../LICENSE.private"),
            ]
            for path in paths:
                (env / path).parent.mkdir(parents=True, exist_ok=True)
                (env / path).write_text(str(path), encoding="utf-8")
            dist = SimpleNamespace(name="a", version="1.2", files=paths, locate_file=env.joinpath)
            with patch("build_release.distributions", return_value=[dist]), \
                    patch("sys.prefix", str(env)), patch("sys.base_prefix", str(base)):
                build_release.notices(app)

            for name in ("LICENSE", "THIRD_PARTY.md"):
                self.assertEqual((app / name).read_bytes(), (build_release.ROOT / name).read_bytes())
            notices = app / "licenses"
            self.assertEqual((notices / "Python.txt").read_text(), "Python license")
            self.assertIn("a 1.2", (notices / "build-packages.txt").read_text().splitlines())
            files = [p.read_text() for p in (notices / "a").rglob("*") if p.is_file()]
            self.assertCountEqual(files, list(map(str, paths[:4])))
            self.assertFalse((notices / "LICENSE.private").exists())
