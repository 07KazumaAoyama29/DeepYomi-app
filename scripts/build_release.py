"""Build a portable, offline-tested archive on the target OS, never upload it."""
from importlib.metadata import distribution, distributions
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile


SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
APP = ROOT / "app"
ASSETS = ("app.js", "backup.js", "index.html", "katex.js", "marked.js", "notes.js", "preview.css",
          "preview.js", "providers.js", "reflection.js", "render.css", "render.js", "style.css")
RESOURCES = ("VERSION", "AGENTS.md", "skills/別の視点/SKILL.md", *("static/" + f for f in ASSETS))
SYSTEM_LIBRARIES = frozenset({
    "libbz2.so.1.0", "libcrypto.so.3", "libssl.so.3", "libffi.so.8", "libgcc_s.so.1",
    "liblzma.so.5", "libstdc++.so.6", "libz.so.1", "libexpat.so.1", "libuuid.so.1",
})


def notices(folder):
    """Copy packaged dependency notices from the dedicated build environment."""
    for source in (ROOT / "LICENSE", ROOT / "notices/THIRD_PARTY.md"):
        shutil.copyfile(source, folder / source.name)
    destination = folder / "licenses"
    destination.mkdir()
    packages = [f"Python {platform.python_version()}"]
    prefix = Path(sys.prefix).resolve()
    for dist in sorted(distributions(), key=lambda d: d.name.lower()):
        packages.append(f"{dist.name} {dist.version}")
        for file in dist.files or ():
            path = Path(file)
            license_dir = path.parts[0].endswith(".dist-info") and path.parts[1:2] == ("licenses",)
            if not license_dir and not file.name.lower().startswith(("license", "copying", "notice", "copyright", "authors")):
                continue
            src = Path(dist.locate_file(file))
            if not src.is_file() or not src.resolve().is_relative_to(prefix):
                continue
            # Preserve vendored notices with identical names, e.g. setuptools/_vendor/*/LICENSE.
            if path.parts[0].endswith(".dist-info") and path.parts[1:-1] in ((), ("licenses",)):
                path = Path(file.name)
            dest = destination / dist.name / path
            if not dest.resolve().is_relative_to(destination.resolve()):
                raise ValueError("Invalid notice path")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
    (destination / "build-packages.txt").write_text("\n".join(packages) + "\n", encoding="utf-8")
    python = f"python{sys.version_info.major}.{sys.version_info.minor}"
    for license_file in (Path(sys.base_prefix) / "LICENSE.txt",
                         Path(sys.base_prefix) / "lib" / python / "LICENSE.txt",
                         Path("/usr/share/doc") / python / "copyright",
                         Path("/usr/share/doc") / f"lib{python}-stdlib" / "copyright"):
        if license_file.is_file():
            shutil.copyfile(license_file, destination / "Python.txt")
            break
    else:
        raise FileNotFoundError("Python license not found in the build environment")


def package_documents(folder, windows):
    """Use the same starter files for new builds and tested bundles."""
    for source in (APP / "VERSION", ROOT / "docs/START.md"):
        shutil.copyfile(source, folder / source.name)
    (folder / "examples").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "examples/walk.md", folder / "examples/walk.md")
    if windows:
        packages = (folder / "licenses" / "build-packages.txt").read_text(encoding="utf-8")
        expected = {"python 3.12.5", "cryptography 51.0.1", "rpds-py 2026.9.1"}
        if not expected.issubset(packages.lower().splitlines()):
            print("WARNING: Review notices/ against the new Windows dependencies before release.",
                  file=sys.stderr)
        for file in ("CPython-3.12.5.txt", "Windows-Rust.txt"):
            shutil.copyfile(ROOT / "notices" / file, folder / "licenses" / file)
    else:
        # Keep the existing Windows release file intact. Its shared notices
        # also cover rpds, cryptography and the OpenSSL embedded in the wheel.
        shared = (ROOT / "notices/Windows-Rust.txt").read_text(encoding="utf-8").split("\n", 1)[1]
        extra = (ROOT / "notices/POSIX-Rust.txt").read_text(encoding="utf-8")
        (folder / "licenses/POSIX-Rust.txt").write_text(
            "DeepYomi macOS and Linux - additional dependency notices\n" +
            shared + "\n" + extra, encoding="utf-8", newline="\n")
        version = platform.python_version()
        if version in ("3.12.10", "3.12.16"):
            # Compared CPython Doc/license.rst with 3.12.5. Only quotation
            # marks changed. The 3.12.16 Expat notice also updates its year.
            text = (ROOT / "notices/CPython-3.12.5.txt").read_text(encoding="utf-8")
            text = text.replace("3.12.5", version).replace("``AS IS''", '"AS IS"').replace("``Software''", '"Software"')
            if version == "3.12.16":
                text = text.replace("2001-2022 Expat maintainers", "2001-2025 Expat maintainers")
            (folder / "licenses/CPython.txt").write_text(text, encoding="utf-8")
        else:
            print("Review CPython third-party credits for this build:", version)


def debian_owner(library):
    """Look up only byte-identical system libraries, including merged /usr."""
    multiarch = sysconfig.get_config_var("MULTIARCH")
    if not multiarch or not shutil.which("dpkg-query"):
        return None
    for root in (Path("/usr/lib"), Path("/lib")):
        candidate = root / multiarch / library.name
        if not candidate.is_file() or candidate.read_bytes() != library.read_bytes():
            continue
        for path in (candidate, candidate.resolve()):
            result = subprocess.run(["dpkg-query", "-S", str(path)], capture_output=True, text=True)
            if result.returncode:
                continue
            owner = result.stdout.split(": ", 1)[0]
            fields = "${binary:Package}\t${Version}\t${source:Package}\t${source:Version}"
            info = subprocess.check_output(["dpkg-query", "-W", "-f=" + fields, owner], text=True)
            return info, Path("/usr/share/doc") / owner.split(":")[0] / "copyright"
    return None


def linux_tree(app, destination):
    """Use distro libraries only when the original bytes match the package."""
    internal = app / "_internal"
    external = {}
    for file in sorted(internal.iterdir()):
        if file.name in SYSTEM_LIBRARIES and not file.is_symlink() and file.is_file():
            owner = debian_owner(file)
            if owner:
                external[file.name] = owner[0]
    def ignore(path, names):
        return set(external) if Path(path) == internal else set()
    tree = shutil.copytree(app, destination, symlinks=True, ignore=ignore)
    return tree, external


def linux_notices(app, common=Path("/usr/share/common-licenses"), *, external=None):
    """Inventory top-level shared objects separately from wheel-private libraries."""
    dest = app / "licenses" / "linux"
    dest.mkdir()
    system = ["library\tbuild_package\tbuild_version\tsource\tsource_version"]
    system.extend(f"{name}\t{info}" for name, info in (external or {}).items())
    (dest / "system.tsv").write_text("\n".join(system) + "\n", encoding="utf-8")
    rows = ["library\tsha256\tpackage\tversion\tsource\tsource_version\tnotice"]
    references = set()
    for library in sorted((app / "_internal").glob("*.so*")):
        if library.is_symlink() or not library.is_file():
            continue
        digest = hashlib.sha256(library.read_bytes()).hexdigest()
        owner = debian_owner(library)
        info, notice = "REVIEW\t-\t-\t-", "REVIEW"
        if owner:
            info, copyright_file = owner
            if copyright_file.is_file():
                notice = copyright_file.parent.name + "/copyright"
                (dest / notice).parent.mkdir(exist_ok=True)
                shutil.copyfile(copyright_file, dest / notice)
                references.update(copyright_file.read_text(encoding="utf-8", errors="replace").splitlines())
        elif library.name == sysconfig.get_config_var("INSTSONAME"):
            python_lib = Path(sys.base_prefix) / "lib" / library.name
            if python_lib.is_file() and python_lib.read_bytes() == library.read_bytes():
                info = f"Python\t{platform.python_version()}\t-\t-"
                notice = "../Python.txt"
        elif library.name.startswith("_cffi_backend."):
            # This extension lives beside system libraries in PyInstaller's tree.
            wheel = distribution("cffi")
            if (any(str(p) == library.name for p in wheel.files or ())
                    and wheel.locate_file(library.name).read_bytes() == library.read_bytes()
                    and (dest.parent / "cffi/LICENSE").is_file()):
                info = f"cffi\t{wheel.version}\t-\t-"
                notice = "../cffi/LICENSE"
        if notice == "REVIEW":
            print("Review Linux library:", library.name)
        rows.append(f"{library.name}\t{digest}\t{info}\t{notice}")
    if common.is_dir():
        for license_file in common.iterdir():
            if license_file.is_file() and any(license_file.name in line for line in references):
                (dest / "common-licenses").mkdir(exist_ok=True)
                shutil.copyfile(license_file, dest / "common-licenses" / license_file.name)
    (dest / "libraries.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print("Linux library notices:", len(rows) - 1)


def write_checksum(archive):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    checksum = archive.with_name(archive.name + ".sha256")
    checksum.write_text(f"{digest}  {archive.name}\n", encoding="ascii", newline="\n")


def main():
    if sys.prefix == sys.base_prefix:
        raise SystemExit("Build in a dedicated venv with requirements-build.txt installed.")
    system = {"darwin":"macOS", "win32":"Windows", "linux":"Linux"}[sys.platform]
    cpu = platform.machine().lower().replace("amd64","x86_64").replace("aarch64","arm64")
    name = f"DeepYomi-{system}-{cpu}"
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    windows = sys.platform == "win32"
    with tempfile.TemporaryDirectory(prefix="DeepYomiBuild-") as temp:
        base = Path(temp)
        command = [sys.executable, "-m", "PyInstaller", "--onedir", "--console",
                   "--log-level", "WARN", "--name", "DeepYomi", "--noupx",
                   "--distpath", str(base / "dist"), "--workpath", str(base / "work"),
                   "--specpath", str(base), "--collect-all", "keyring",
                   "--collect-data", "certifi", "--collect-data", "jsonschema_specifications",
                   "--copy-metadata", "keyring"]
        # The app uses the browser for input, not the interactive Python console.
        if system == "Linux":
            command.extend(["--exclude-module", "readline"])
        for resource in RESOURCES:
            command.extend(["--add-data", f"{APP / resource}:{Path(resource).parent.as_posix()}"])
        if system == "macOS":
            command = [sys.executable, "-m", "PyInstaller", "--log-level", "WARN",
                       "--distpath", str(base / "dist"), "--workpath", str(base / "work"),
                       str(SCRIPTS / "macos.spec")]
        else:
            command.append(str(APP / "server.py"))
        subprocess.run(command, check=True, cwd=ROOT)
        app = base / "dist" / "DeepYomi"
        if windows:
            # Windows 10/11 use the operating system's Universal CRT. Test the
            # actual distribution tree without the SDK's app-local copies.
            app = shutil.copytree(app, base / "package" / "DeepYomi",
                                  ignore=shutil.ignore_patterns("ucrtbase.dll", "api-ms-win-*.dll"))
        if system == "Linux":
            app, external = linux_tree(app, base / "package" / "DeepYomi")
            launcher = app / "DeepYomi.command"
            shutil.copyfile(SCRIPTS / launcher.name, launcher)
            launcher.chmod(0o755)
        elif system == "macOS":
            app = base / "package" / "DeepYomi"
            app.mkdir(parents=True)
            (base / "dist/DeepYomi.app").rename(app / "DeepYomi.app")
        notices(app)
        if system == "Linux":
            linux_notices(app, external=external)
        elif system == "macOS":
            # The core wheel omits License.txt, present in the 13.1 sdist.
            if distribution("pyobjc-core").version != "13.1":
                raise ValueError("Review PyObjC Core license for the new version")
            shutil.copyfile(ROOT / "notices/pyobjc-core-13.1.txt", app / "licenses/pyobjc-core-13.1.txt")
        package_documents(app, windows)
        exe = app / {"Windows": "DeepYomi.exe", "Linux": "DeepYomi.command",
                     "macOS": "DeepYomi.app/Contents/MacOS/DeepYomi"}[system]
        result = subprocess.run([str(exe), "--self-test"], cwd=base, check=True, timeout=60,
                                stdout=None if windows else subprocess.PIPE, text=True)
        if not windows:
            print(result.stdout, end="")
            versions = [s for s in result.stdout.splitlines() if s.startswith(("Python SSL:", "cryptography SSL:"))]
            if len(versions) != 2:
                raise RuntimeError("Missing OpenSSL runtime information")
            with (app / "licenses/POSIX-Rust.txt").open("a", encoding="utf-8", newline="\n") as credits:
                credits.write("\nOpenSSL runtime versions in the packaged self-test\n")
                credits.write("\n".join(versions) + "\n")
                credits.write("OpenSSL 3 and later: see the Apache License 2.0 above.\n")
                credits.write("https://openssl-library.org/source/license/\n")
        if windows:
            archive = Path(shutil.make_archive(str(base / name), "zip", app.parent, app.name))
        else:
            archive = base / (name + ".tar.gz")
            with tarfile.open(archive, "w:gz", compresslevel=6) as out:
                def anonymous(info):
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    return info
                out.add(app, arcname="DeepYomi", filter=anonymous)
        target = dist / archive.name
        with tempfile.NamedTemporaryFile(dir=dist, delete=False) as stage:
            with archive.open("rb") as src:
                shutil.copyfileobj(src, stage)
        os.replace(stage.name, target)
        write_checksum(target)
        print(target)


if __name__ == "__main__":
    main()
