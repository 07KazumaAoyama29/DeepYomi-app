"""Offline checks for the release notices, without running PyInstaller."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build_release


class ReleaseNoticesTest(unittest.TestCase):
    def test_windows_preview_documents(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            licenses = app / "licenses"
            licenses.mkdir()
            versions = licenses / "build-packages.txt"
            versions.write_text("Python 3.12.5\ncryptography 51.0.1\nrpds-py 2026.9.1\n")
            build_release.package_documents(app, True)
            for file in ("VERSION", "START.md", "examples/walk.md"):
                self.assertEqual((app / file).read_bytes(), (build_release.ROOT / file).read_bytes())
            for file in ("CPython-3.12.5.txt", "Windows-Rust.txt"):
                self.assertEqual((licenses / file).read_bytes(),
                                 (build_release.ROOT / "notices" / file).read_bytes())
            versions.write_text("Python 3.13.0\n")
            with patch("build_release.sys.stderr") as warnings:
                build_release.package_documents(app, True)
            self.assertIn("Review notices/", warnings.write.call_args_list[0].args[0])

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
