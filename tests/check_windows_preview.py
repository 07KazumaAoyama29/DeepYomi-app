"""Cross-check the Windows preview assets against the reviewed version and release notes."""
from hashlib import file_digest
from pathlib import Path
import sys
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
ZIP = "DeepYomi-Windows-x86_64.zip"
CHECK = "DeepYomi-Check.html"


def check(folder):
    version = (ROOT / "app/VERSION").read_text(encoding="utf-8").strip()
    names = {ZIP, ZIP + ".sha256", CHECK}
    if {file.name for file in folder.iterdir()} != names:
        raise ValueError("Expected only the Windows ZIP, its .sha256 file and the offline checker")
    if any((folder / name).is_symlink() or not (folder / name).is_file() for name in names):
        raise ValueError("Expected regular files")
    archive = folder / ZIP
    with archive.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    if (folder / (ZIP + ".sha256")).read_text(encoding="ascii").split() != [digest, ZIP]:
        raise ValueError("Checksum or ZIP filename mismatch")
    with ZipFile(archive) as package:
        if package.read("DeepYomi/VERSION").decode("utf-8").strip() != version:
            raise ValueError("ZIP version mismatch")
    html = (folder / CHECK).read_text(encoding="utf-8")
    if html != (ROOT / "docs" / CHECK).read_text(encoding="utf-8"):
        raise ValueError("Checker differs from the repository copy")
    required = (f'id="expected">{digest}</code>', f'const expectedSize = {archive.stat().st_size}\n',
                f'v{version} ', ZIP)
    if not all(value in html for value in required):
        raise ValueError("Update the checker version, size, filename or SHA-256")
    notes = (ROOT / "docs/windows-preview.md").read_text(encoding="utf-8")
    if not all(value in notes for value in (*names, f"v{version}｜", digest)):
        raise ValueError("Release notes do not match the Windows assets")
    print(f"Windows v{version} OK  {digest}")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
