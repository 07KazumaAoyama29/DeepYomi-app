"""Offline checks for the release notices, without running PyInstaller."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build_release


ROOT = Path(__file__).resolve().parents[1]


class ReleaseNoticesTest(unittest.TestCase):
    def test_only_identical_distro_libraries_become_external(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "original"
            libs = source / "_internal"
            libs.mkdir(parents=True)
            for name in ("libssl.so.3", "libffi.so.8", "libpython3.12.so.1.0", "_cffi_backend.so"):
                (libs / name).write_bytes(b"test")
            owner = ("libssl3:amd64\t3\topenssl\t3", Path(tmp))
            with patch("build_release.debian_owner", side_effect=lambda p: owner if p.name == "libssl.so.3" else None):
                app, external = build_release.linux_tree(source, Path(tmp) / "app")
            self.assertEqual(external, {"libssl.so.3": owner[0]})
            self.assertTrue((libs / "libssl.so.3").exists())
            self.assertEqual({p.name for p in (app / "_internal").iterdir()},
                             {"libffi.so.8", "libpython3.12.so.1.0", "_cffi_backend.so"})

    def test_intel_source_build_checks_runtime_without_wheel_manifest(self):
        from check_posix_release import check_rust_notices
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            sboms = app / "_internal/cryptography-51.0.1.dist-info/sboms"
            sboms.mkdir(parents=True)
            (sboms / "cryptography-rust.cyclonedx.json").write_text('{"components":[]}')
            folder = app / "licenses"
            folder.mkdir()
            (folder / "build-packages.txt").write_text("cryptography 51.0.1\nrpds-py 2026.9.1\n")
            runtime = "Python SSL: OpenSSL 3.0.16\ncryptography SSL: OpenSSL 3.5.0\n"
            (folder / "POSIX-Rust.txt").write_text("\n" + runtime)
            with patch("sys.platform", "darwin"), patch("platform.machine", return_value="x86_64"), \
                    patch("builtins.print"):
                check_rust_notices(app, set(), set(), runtime)
                with self.assertRaises(ValueError):
                    check_rust_notices(app, set(), set(), runtime.replace("3.5.0", "3.5.1"))
                with patch("platform.machine", return_value="arm64"), self.assertRaises(FileNotFoundError):
                    check_rust_notices(app, set(), set(), runtime)
                (sboms / "sbom.json").write_text('{"components":[{"name":"openssl","version":"4.1.1"}]}')
                with self.assertRaisesRegex(ValueError, "differs"):
                    check_rust_notices(app, set(), set(), runtime)

    def test_posix_notices_include_shared_and_platform_specific_credits(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "licenses").mkdir()
            build_release.package_documents(app, False)
            text = (app / "licenses/POSIX-Rust.txt").read_text(encoding="utf-8")
            self.assertNotIn("DeepYomi Windows x86_64", text)
            for name in ("rpds-1.2.1/", "OpenSSL 4.1.1 -", "object-0.37.3/",
                         "miniz_oxide-0.9.1/", "gimli-0.34.0/", "gimli-0.32.3/"):
                self.assertIn("\n" + name, text)

    def test_linux_cffi_requires_identical_extension_and_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            name = "_cffi_backend.cpython-312-example.so"
            wheel = SimpleNamespace(version="1.0", files=[name], locate_file=root.joinpath)
            (root / name).write_bytes(b"original")
            for case, binary, licensed in (("ok", b"original", True), ("changed", b"other", True),
                                           ("missing", b"original", False)):
                app = root / case
                (app / "_internal").mkdir(parents=True)
                (app / "_internal" / name).write_bytes(binary)
                (app / "licenses/cffi").mkdir(parents=True)
                if licensed:
                    (app / "licenses/cffi/LICENSE").write_text("license")
                with patch("build_release.debian_owner", return_value=None), \
                        patch("build_release.distribution", return_value=wheel), patch("builtins.print"):
                    build_release.linux_notices(app, root / "unused")
                row = (app / "licenses/linux/libraries.tsv").read_text().splitlines()[1]
                self.assertEqual(row.split("\t")[-1], "../cffi/LICENSE" if case == "ok" else "REVIEW")

    def test_linux_notices_record_provenance_and_unmatched_libraries(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            app = base / "DeepYomi"
            libs = app / "_internal"
            libs.mkdir(parents=True)
            (app / "licenses").mkdir()
            (libs / "libexample.so.1").write_bytes(b"example")
            (libs / "libother.so").write_bytes(b"unknown")
            source = base / "example" / "copyright"
            source.parent.mkdir()
            source.write_text("See /usr/share/common-licenses/Example")
            common = base / "common"
            common.mkdir()
            (common / "Example").write_text("full text")
            owner = ("example:amd64\t1.0\texample-src\t1.0", source)
            with patch("build_release.debian_owner", side_effect=[owner, None]), patch("builtins.print"):
                build_release.linux_notices(app, common)
            dest = app / "licenses" / "linux"
            rows = (dest / "libraries.tsv").read_text().splitlines()
            self.assertEqual(len(rows), 3)
            self.assertTrue(rows[1].endswith(owner[0] + "\texample/copyright"))
            self.assertTrue(rows[2].endswith("\tREVIEW"))
            self.assertNotIn(tmp, "\n".join(rows))
            self.assertEqual((dest / "example/copyright").read_bytes(), source.read_bytes())
            self.assertEqual((dest / "common-licenses/Example").read_text(), "full text")

    def test_windows_preview_documents(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            licenses = app / "licenses"
            licenses.mkdir()
            versions = licenses / "build-packages.txt"
            versions.write_text("Python 3.12.5\ncryptography 51.0.1\nrpds-py 2026.9.1\n")
            build_release.package_documents(app, True)
            for file, source in (("VERSION", "app/VERSION"), ("START.md", "docs/START.md"),
                                 ("examples/walk.md", "examples/walk.md")):
                self.assertEqual((app / file).read_bytes(), (ROOT / source).read_bytes())
            for file in ("CPython-3.12.5.txt", "Windows-Rust.txt"):
                self.assertEqual((licenses / file).read_bytes(),
                                 (ROOT / "notices" / file).read_bytes())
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

            for name, source in (("LICENSE", "LICENSE"), ("THIRD_PARTY.md", "notices/THIRD_PARTY.md")):
                self.assertEqual((app / name).read_bytes(), (ROOT / source).read_bytes())
            notices = app / "licenses"
            self.assertEqual((notices / "Python.txt").read_text(), "Python license")
            self.assertIn("a 1.2", (notices / "build-packages.txt").read_text().splitlines())
            files = [p.read_text() for p in (notices / "a").rglob("*") if p.is_file()]
            self.assertCountEqual(files, list(map(str, paths[:4])))
            self.assertFalse((notices / "LICENSE.private").exists())
