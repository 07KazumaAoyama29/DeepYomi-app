"""Build a portable, offline-tested archive on the target OS, never upload it."""
from importlib.metadata import distributions
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parent
ASSETS = ("app.js", "index.html", "katex.js", "marked.js", "notes.js", "preview.css",
          "preview.js", "providers.js", "reflection.js", "render.css", "render.js", "style.css")


def notices(folder):
    """Copy packaged dependency notices from the dedicated build environment."""
    destination = folder / "licenses"
    destination.mkdir()
    for dist in distributions():
        for file in dist.files or ():
            if file.name.lower().startswith(("license", "copying", "notice", "copyright")):
                src = Path(dist.locate_file(file))
                if src.is_file() and src.resolve().is_relative_to(Path(sys.prefix).resolve()):
                    dest = destination / dist.name / src.name
                    dest.parent.mkdir(exist_ok=True)
                    shutil.copyfile(src, dest)
    for license_file in (Path(sys.base_prefix) / "LICENSE.txt",
                         Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt",
                         Path("/usr/share/doc/python3.12/copyright")):
        if license_file.is_file():
            shutil.copyfile(license_file, destination / "Python.txt")
            break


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
        for resource in ("AGENTS.md", "skills/別の視点/SKILL.md", *("static/" + f for f in ASSETS)):
            command.extend(["--add-data", f"{ROOT / resource}:{Path(resource).parent.as_posix()}"])
        subprocess.run([*command, str(ROOT / "server.py")], check=True, cwd=ROOT)
        app = base / "dist" / "DeepYomi"
        for file in ("THIRD_PARTY.md", "VERSION", "START.md"):
            shutil.copyfile(ROOT / file, app / file)
        if not windows:
            launcher = app / "DeepYomi.command"
            shutil.copyfile(ROOT / launcher.name, launcher)
            launcher.chmod(0o755)
        notices(app)
        exe = app / ("DeepYomi.exe" if windows else "DeepYomi.command")
        subprocess.run([str(exe), "--self-test"], cwd=base, check=True, timeout=60)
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
        print(target)


if __name__ == "__main__":
    main()
