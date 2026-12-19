"""Offline release preflight. Print counts and locations, never matched values.

Run with Python 3.12 from a trusted local checkout. Checks all Git refs,
tracked working files and optionally the outer ZIP/tar.gz members in dist.
This is a heuristic. Review authors, artwork, nested packages and prose
manually before publishing. No untracked workspace scan or archive extraction.
"""
import argparse
from collections import Counter
from hashlib import file_digest, sha256
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
# The exact upstream cryptography and rpds binaries reviewed for Rust build
# paths. Updating either wheel triggers a new review for matching paths.
REVIEWED_BUILD_PATHS = {
    # PyPI cryptography 51.0.1, cp311-abi3 manylinux 2.28 / 2.34 aarch64.
    # Verified wheel digests and Cargo registry paths in the native module.
    "2108c3133e235f810be6fed3428a39a7e4dc9f8c2ed9a2ddf29fba8f774e7c26",
    "55a2172f3e1f53a30b53b4a9ca603ac81859e6bebc56ef323c9b6c7a02399d50",
    "2ae1a27cbab160132751b03aea62b83a397ba1c050e17e786204c1061dc3468b",
    "f2151350525864528ac0664f461ea49444b787834f05a0c96f34fb3ac2690046",
    "a4293d463889c7d16c69908e36d32a3ee2c983cfe76eb24ff207bdf9a1a3d424",
}
EMAIL = re.compile(rb"(?i)(?<![\w.+-])[\w.+-]+@(?!example\.(?:com|org|net)\b)[\w.-]+\.[a-z]{2,}\b")
# The approved contact is public. Changes to upstream credits trigger review.
PUBLIC_CONTACT = b"kazuma-a@akamafu.com"
OWNER_NOREPLY = b"90909550+07KazumaAoyama29@users.noreply.github.com"
COMMIT_IDENTITIES = {
    b"DeepYomi <deepyomi@localhost>",
    b"07KazumaAoyama29 <" + OWNER_NOREPLY + b">",
}
CPYTHON_CREDITS = "48431ec2c8d750f3448a078b70493bc479305738076cd5caee390156cc2a4dd6"
PRIVATE = re.compile(
    r"(?i)(?:^|/)(?:\.git|\.env[^/]*|\.codex|\.venv|\.build-venv|DeepYomiData|ReadingLabData|"
    r"library|windows-terms\.txt|auth\.json\.pending|(?:chat-instructions|auth|tokens?|credentials|provider|cli-check|generation(?:-\w+)?|"
    r"location|last-backup|reflection|topics|metadata)\.json|DeepYomi-\d{8}-\d{6}(?:-\d+)?\.zip|"
    r"\.DeepYomi-[^/]+\.partial|[^/]+\.(?:log|key|pfx|p12|sqlite\w*))($|/)"
)
RULES = {
    "credential": re.compile(
        rb"\b(?:sk-(?:proj-|svcacct-|ant-)?[\w-]{20,}|AIza[\w-]{30,}|gh[pousr]_[\w-]{20,}|"
        rb"github_pat_\w{20,}|AKIA[A-Z0-9]{16}|eyJ[\w-]{14,}\.eyJ[\w-]{6,}|[Bb]earer [\w.-]{20,})"
        rb"|-----BEGIN [A-Z0-9 ]{0,15}PRIVATE KEY-----"
    ),
    "literal": re.compile(
        rb"""(?i)\b(?:refresh_token|access_token|client_secret|api[_-]?key|password|authorization|id_token)"""
        rb"""["']?\s*[:=]\s*["'][a-z0-9_+/=~.-]{14,}"""
    ),
    "home path": re.compile(rb"(?i)(?:[a-z]:[\\/]+users[\\/]+|/(?:home|Users)/)[\w.-]+[\\/]"),
}


def git(*args, data=None):
    return subprocess.check_output(["git", *args], cwd=ROOT, input=data)


def linux_runtime_digests(path, runtime):
    """Recognize only unchanged CPython binaries from the reviewed runner release."""
    # actions/python-versions release 3.12.16-40260402378, Ubuntu 22.04.
    upstream = {
        "DeepYomi-Linux-x86_64.tar.gz": "ebdd874c6bb02d1ade9069da60b6b09f8346ba0ae0db11e60e6ce90cf5542fb7",
        "DeepYomi-Linux-arm64.tar.gz": "3d21bfd81696dfcea3eb6007d2e6085f4abd114a3d402d1c9af088647ab8c1f9",
    }
    if path.name not in upstream or not path.resolve().is_relative_to(ROOT / "dist"):
        raise ValueError("Select a Linux candidate within dist")
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    if path.with_name(path.name + ".sha256").read_text("ascii").split() != [digest, path.name]:
        raise ValueError("Candidate hash mismatch")
    result = {}
    with runtime.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != upstream[path.name]:
            raise ValueError("Unexpected upstream archive or CPU")
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:gz") as archive:
            for item in archive:
                name = item.name.removeprefix("./")
                if not item.isfile() or not re.fullmatch(
                        r"lib/(libpython3\.12\.so\.1\.0|python3\.12/lib-dynload/[^/]+\.so)", name):
                    continue
                data = archive.extractfile(item).read()
                if set(RULES["home path"].findall(data)) == {b"/home/" + b"runner/"}:
                    result["DeepYomi/_internal/" + name[4:]] = sha256(data).digest()
    return result


def check(archives=False, linux_preview=None):
    counts, hits = Counter(), set()
    python_files = linux_runtime_digests(*linux_preview) if linux_preview else {}

    def inspect(scope, name, data=b""):
        counts[scope] += 1
        raw = name.encode("utf-8", "replace")
        if PRIVATE.search(name.replace("\\", "/")) or any(p.search(raw) for p in RULES.values()):
            hits.add((scope, "sensitive path", "(redacted)"))
            return
        for label, pattern in RULES.items():
            if pattern.search(data):
                if label == "home path" and sha256(data).hexdigest() in REVIEWED_BUILD_PATHS:
                    counts["reviewed third-party binaries"] += 1
                    continue
                if (label == "home path" and linux_preview and scope == linux_preview[0].name
                        and name in python_files and sha256(data).digest() == python_files[name]):
                    counts["verified upstream CPython binaries"] += 1
                    continue
                hits.add((scope, label, name))
        if scope in {"working", "blob", "commit", "tag"} and b"\0" not in data:
            for match in EMAIL.finditer(data):
                if match.group() in (PUBLIC_CONTACT, OWNER_NOREPLY):
                    counts["approved public contact"] += 1
                elif sha256(data).hexdigest() == CPYTHON_CREDITS:
                    counts["reviewed CPython credits"] += 1
                    break
                else:
                    hits.add((scope, "review email", name))
                    break
        if scope == "commit":
            for identity in re.findall(rb"(?m)^(?:author|committer) (.*)$", data):
                if identity.rsplit(b" ", 2)[0] not in COMMIT_IDENTITIES:
                    hits.add((scope, "review identity", name))
                    break

    for name in git("ls-files", "-z").decode().split("\0")[:-1]:
        path = ROOT / name
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT) or PRIVATE.search(name):
            hits.add(("working", "review path", "(redacted)"))
            continue
        inspect("working", name, path.read_bytes())

    objects = git("-c", "core.quotePath=false", "rev-list", "--objects", "--all").splitlines()
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as reader:
        for row in objects:
            oid, _, path = row.partition(b" ")
            reader.stdin.write(oid + b"\n")
            reader.stdin.flush()
            _, kind, size = reader.stdout.readline().split()
            data = reader.stdout.read(int(size))
            if reader.stdout.read(1) != b"\n":
                raise RuntimeError("Incomplete Git object")
            inspect(kind.decode(), (path or oid[:12]).decode("utf-8", "replace"), data)
        reader.stdin.close()
        if reader.wait():
            raise RuntimeError("Git scan failed")

    if archives or linux_preview:
        dist = ROOT / "dist"
        files = [linux_preview[0]] if linux_preview else sorted(
            [*dist.glob("DeepYomi-*.zip"), *dist.glob("DeepYomi-*.tar.gz")])
        if not files:
            raise RuntimeError("No release files")
        for path in files:
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise RuntimeError("Unexpected release path")
            if path.suffix == ".zip":
                with zipfile.ZipFile(path) as archive:
                    for member in archive.infolist():
                        inspect(path.name, member.filename, archive.read(member))
            else:
                with tarfile.open(path, "r:gz") as archive:
                    if linux_preview and archive.extractfile("DeepYomi/VERSION").read() != (ROOT / "app/VERSION").read_bytes():
                        raise ValueError("Candidate version mismatch")
                    for member in archive:
                        data = archive.extractfile(member).read() if member.isfile() else member.linkname.encode()
                        inspect(path.name, member.name, data)

    print("Checked:", dict(counts))
    for row in sorted(hits):
        print(*row)
    return int(bool(hits))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--archives", action="store_true")
    options.add_argument("--linux-preview", nargs=2, type=Path, metavar=("CANDIDATE", "UPSTREAM_PYTHON"))
    args = parser.parse_args()
    raise SystemExit(check(args.archives, args.linux_preview))
