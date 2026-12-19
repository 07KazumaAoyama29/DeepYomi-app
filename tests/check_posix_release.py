"""Test a locally built tarball on its target OS. Do not run untrusted archives."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

from check_release import request, smoke


ROOT = Path(__file__).resolve().parents[1]


def inspect_native_files(app, system, self_test, preview=False):
    """Report version requirements and embedded crate names without build paths."""
    versions, crates, revisions = set(), set(), set()
    for path in app.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name.startswith(("_rust.", "rpds.")) and path.suffix == ".so":
            binary = path.read_bytes()
            crates.update(re.findall(rb"/([a-zA-Z0-9_-]+-\d+\.\d+\.\d+)/src/", binary))
            revisions.update(re.findall(rb"/rustc/([0-9a-f]{40})/", binary))
        if system == "Linux":
            with path.open("rb") as stream:
                if stream.read(4) != b"\x7fELF":
                    continue
            info = subprocess.check_output(["readelf", "--version-info", path], env=dict(os.environ, LC_ALL="C"))
            needs = info.partition(b"Version needs section")[2]
            versions.update(tuple(map(int, v.split(b"."))) for v in re.findall(rb"Name: GLIBC_([0-9.]+)", needs))
            if preview:
                # Only run ldd on our own trusted builds. Simulate the bootloader's search path.
                env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin", "LD_LIBRARY_PATH": str(app / "_internal")}
                linked = subprocess.check_output(["ldd", path], env=env, stderr=subprocess.STDOUT, text=True)
                if "not found" in linked or "/hostedtoolcache/" in linked or "/.build-venv/" in linked:
                    raise ValueError(f"Unresolved or build-only dependency: {path.name}")
    print("Embedded Rust versions for review:", ", ".join(c.decode() for c in sorted(crates)))
    check_rust_notices(app, crates, revisions, self_test)
    if system == "Linux":
        print("Highest GLIBC version in ELF requirements:", ".".join(map(str, max(versions))))
        if preview and max(versions) > (2, 35):
            raise ValueError("Build requires a newer glibc than Ubuntu 22.04")
    else:
        status = subprocess.run(["codesign", "-dv", "--verbose=4", app / "DeepYomi.app"],
                                capture_output=True, text=True, check=True)
        for line in status.stderr.splitlines():
            if line.startswith(("Signature=", "CodeDirectory ", "Timestamp=")):
                print("macOS launcher:", line)


def check_rust_notices(app, crates, revisions, self_test):
    packages = (app / "licenses/build-packages.txt").read_text(encoding="utf-8").lower()
    if not {"cryptography 51.0.1", "rpds-py 2026.9.1"}.issubset(packages.splitlines()):
        raise ValueError("Review Rust notices against changed Python wheels")
    notices = (app / "licenses/POSIX-Rust.txt").read_text(encoding="utf-8")
    expected = {name.decode() + "/" for name in crates}
    expected.update("rust-lang/rust @ " + rev.decode() + "-COPYRIGHT" for rev in revisions)
    # Compare the frozen process to the build, even for source-built cryptography.
    runtime = {}
    for label in ("Python", "cryptography"):
        line, = (s for s in self_test.splitlines() if s.startswith(label + " SSL:"))
        match = re.match(r"\w+ SSL: OpenSSL ([34]\.\d+\.\d+)\b", line)
        if not match or "\n" + line + "\n" not in notices:
            raise ValueError(f"Review {label} OpenSSL runtime and license")
        runtime[label] = match[1]
    # Intel Mac builds from source lack the wheel's OpenSSL manifest.
    internal = app / "_internal"
    if (app / "DeepYomi.app").is_dir():
        internal = app / "DeepYomi.app/Contents/Resources"
    sboms, = internal.glob("cryptography-*.dist-info/sboms")
    for file in ("cryptography-rust.cyclonedx.json", "sbom.json"):
        if (file == "sbom.json" and not (sboms / file).exists()
                and sys.platform == "darwin" and platform.machine() == "x86_64"):
            print("Intel Mac source build: checked packaged OpenSSL version", runtime["cryptography"])
            continue
        for item in json.loads((sboms / file).read_text(encoding="utf-8"))["components"]:
            name, version = item["name"], item["version"]
            if name == "openssl" and file == "sbom.json":
                if runtime["cryptography"] != version:
                    raise ValueError("OpenSSL runtime differs from wheel manifest")
                expected.add(f"OpenSSL {version} -")
            elif not name.startswith("cryptography-"):
                expected.add(f"{name}-{version}/")
    missing = [key for key in sorted(expected) if "\n" + key not in notices]
    if missing:
        raise ValueError(f"Missing Rust or OpenSSL notices: {missing}")
    print("Rust and OpenSSL notice references checked:", len(expected))


def check_linux_notices(app, preview=False):
    folder = app / "licenses/linux"
    rows = (folder / "libraries.tsv").read_text(encoding="utf-8").splitlines()
    libraries = {p.name: p for p in (app / "_internal").glob("*.so*")
                 if p.is_file() and not p.is_symlink()}
    if not libraries:
        raise ValueError("Empty Linux library inventory")
    if preview:
        sys.path.insert(0, str(ROOT / "scripts"))
        from build_release import SYSTEM_LIBRARIES
        system = (folder / "system.tsv").read_text(encoding="utf-8").splitlines()[1:]
        if not system or SYSTEM_LIBRARIES.intersection(libraries):
            raise ValueError("Check Linux system library separation")
        for line in system:
            name, package, version, source, source_version = line.split("\t")
            if name not in SYSTEM_LIBRARIES or not package or (app / "_internal" / name).exists():
                raise ValueError("Incorrect Linux system dependency")
        print("OS libraries supplied by the desktop:", ", ".join(s.split("\t")[0] for s in system))
    for row in rows[1:]:
        name, digest, package, version, source, source_version, notice = row.split("\t")
        library = libraries.pop(name)
        if hashlib.sha256(library.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Linux library changed: {name}")
        if notice == "REVIEW":
            raise ValueError(f"Missing Linux library attribution: {name}")
        path = (folder / notice).resolve(strict=True)
        if not path.is_relative_to(app / "licenses") or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Invalid notice for {name}")
    if libraries:
        raise ValueError(f"Unlisted Linux libraries: {sorted(libraries)}")


def browser_check(port, home, data, book_id):
    # All fixtures and the server profile belong to this smoke test.
    sys.path.insert(0, str(ROOT / "app"))
    from test_storage import pdf, picture
    fixtures = []
    for item in (pdf(), picture("PNG")):
        path = home / item["name"]
        path.write_bytes(base64.b64decode(item["data"]))
        fixtures.append(path)
    subprocess.run(["node", ROOT / "tests/browser_release.cjs", str(port), *fixtures],
                   check=True, timeout=100)
    result = request(port, "book", id=book_id)
    assert result["title"] == "銀河の図書館 改訂版"
    assert result["output"] == "銀河の読書会で、銀河の図を読む。"
    assert len(result["attachments"]) == 2
    assert any(t["title"] == "銀河の色は？" for t in result["topics"])
    extracted, = (data / "DeepYomiData").rglob("*.pdf.txt")
    assert "Cloud-72" in extracted.read_text(encoding="utf-8")
    print("Browser, Japanese title rename, PDF extraction, PNG, search and save OK")


def check_mac_app(app, cpu):
    assert (app / "licenses/pyobjc-core-13.1.txt").read_bytes() == (ROOT / "notices/pyobjc-core-13.1.txt").read_bytes()
    if not any(p.name.lower() == "license.txt" and p.parent.name.lower() == "pyobjc-framework-cocoa"
               for p in (app / "licenses").glob("*/*")):
        raise ValueError("Missing PyObjC Cocoa notice")
    bundle = app / "DeepYomi.app"
    exe = bundle / "Contents/MacOS/DeepYomi"
    info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
    version = (app / "VERSION").read_text(encoding="utf-8").strip().partition("-preview.")
    assert info["CFBundleExecutable"] == exe.name and info["CFBundleIdentifier"] == "com.akamafu.DeepYomi"
    assert info["CFBundleShortVersionString"] == version[0] and info["CFBundleVersion"] == (version[2] or "1")
    assert (bundle / "Contents/Resources" / info["CFBundleIconFile"]).is_file()
    archs = subprocess.check_output(["lipo", "-archs", exe], text=True)
    if cpu not in archs.split():
        raise ValueError(f"Unexpected Mach-O architecture: {archs}")
    subprocess.run(["codesign", "--verify", "--deep", "--strict", bundle], check=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    with subprocess.Popen([exe, "--test-app", "--test-port", str(port)], cwd=app.parent,
                          stdout=subprocess.PIPE, text=True) as process:
        try:
            deadline = time.monotonic() + 35
            connected = False
            while process.poll() is None and time.monotonic() < deadline:
                try:
                    connected = b"DeepYomi" in request(port, "/")
                    break
                except ConnectionRefusedError:
                    time.sleep(.1)
            stdout, _ = process.communicate(timeout=15)
            print(stdout, end="")
            if process.returncode or not connected or "DeepYomi AppKit stopped" not in stdout:
                raise RuntimeError("AppKit launch or shutdown failed")
        finally:
            if process.poll() is None:
                process.kill()
    with socket.socket() as probe:
        if not probe.connect_ex(("127.0.0.1", port)):
            raise RuntimeError("Local server remained active after AppKit quit")
    print("Mac app bundle, AppKit lifecycle and local server shutdown OK")


def check(archive, browser=False, preview=False):
    system = {"darwin": "macOS", "linux": "Linux"}[sys.platform]
    cpu = platform.machine().lower().replace("aarch64", "arm64")
    if archive.name != f"DeepYomi-{system}-{cpu}.tar.gz":
        raise ValueError("Archive name does not match the current OS and CPU")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    checksum = archive.with_name(archive.name + ".sha256")
    if checksum.read_text(encoding="ascii").split() != [digest, archive.name]:
        raise ValueError("Checksum mismatch")
    with tempfile.TemporaryDirectory(prefix="読書 アプリ ") as tmp:
        # macOS may place temporary files under /var, a link to /private/var.
        root = Path(tmp).resolve(strict=True)
        app = root / "DeepYomi"
        with tarfile.open(archive, "r:gz") as bundle:
            for item in bundle.getmembers():
                if (not item.name.startswith("DeepYomi/") and item.name != "DeepYomi"
                        or ".." in Path(item.name).parts or item.uid or item.gid
                        or item.uname or item.gname):
                    raise ValueError(f"Unexpected archive entry: {item.name}")
                if "readline" in Path(item.name).name.lower() and system == "Linux":
                    raise ValueError(f"Unexpected Readline dependency: {item.name}")
            bundle.extractall(root, filter="data")
        for link in app.rglob("*"):
            if link.is_symlink() and not link.resolve(strict=True).is_relative_to(app):
                raise ValueError(f"External link: {link.name}")
        documents = {
            "VERSION": "app/VERSION",
            "LICENSE": "LICENSE",
            "START.md": "docs/START.md",
            "THIRD_PARTY.md": "notices/THIRD_PARTY.md",
            "examples/walk.md": "examples/walk.md",
        }
        for name, source in documents.items():
            if (app / name).read_bytes() != (ROOT / source).read_bytes():
                raise ValueError(f"Wrong or outdated file: {name}")
        for name in ("licenses/Python.txt", "licenses/build-packages.txt"):
            if not (app / name).stat().st_size:
                raise ValueError(f"Missing notice: {name}")
        if preview and not (app / "licenses/CPython.txt").is_file():
            raise ValueError("Unreviewed CPython version")
        if system == "macOS":
            check_mac_app(app, cpu)
        else:
            for name in ("DeepYomi", "DeepYomi.command"):
                if not os.access(app / name, os.X_OK):
                    raise ValueError(f"Not executable: {name}")
            if (app / "DeepYomi.command").read_bytes() != (ROOT / "scripts/DeepYomi.command").read_bytes():
                raise ValueError("Wrong Linux launcher")
            with (app / "DeepYomi").open("rb") as stream:
                header = stream.read(20)
            if header[:6] != b"\x7fELF\x02\x01" or int.from_bytes(header[18:20], "little") != {
                    "x86_64": 62, "arm64": 183}[cpu]:
                raise ValueError("Unexpected ELF architecture")
        names = sorted({p.name for p in app.rglob("lib*")
                        if p.is_file() and (".so" in p.name or p.suffix == ".dylib")})
        print("Native libraries for review:", ", ".join(names), flush=True)
        self_test = smoke(app, browser_check if browser else None)
        inspect_native_files(app, system, self_test, preview)
        if system == "Linux":
            check_linux_notices(app, preview)
        print("Verified:", archive.name, digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--preview", action="store_true", help="Require reviewed Python and Ubuntu 22.04 compatibility")
    args = parser.parse_args()
    check(args.archive, args.browser, args.preview)
