"""Offline release preflight. Print counts and locations, never matched values.

Run with Python 3.12 from a trusted local checkout. Checks all Git refs,
tracked working files and optionally the outer ZIP/tar.gz members in dist.
This is a heuristic. Review authors, artwork, nested packages and prose
manually before publishing. No untracked workspace scan or archive extraction.
"""
from collections import Counter
from hashlib import sha256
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
    "2ae1a27cbab160132751b03aea62b83a397ba1c050e17e786204c1061dc3468b",
    "f2151350525864528ac0664f461ea49444b787834f05a0c96f34fb3ac2690046",
    "a4293d463889c7d16c69908e36d32a3ee2c983cfe76eb24ff207bdf9a1a3d424",
}
EMAIL = re.compile(rb"(?i)(?<![\w.+-])[\w.+-]+@(?!example\.(?:com|org|net)\b)[\w.-]+\.[a-z]{2,}\b")
# The approved contact is public. Changes to upstream credits trigger review.
PUBLIC_CONTACT = b"kazuma-a@akamafu.com"
CPYTHON_CREDITS = "48431ec2c8d750f3448a078b70493bc479305738076cd5caee390156cc2a4dd6"
PRIVATE = re.compile(
    r"(?i)(?:^|/)(?:\.git|\.env[^/]*|\.codex|\.venv|\.build-venv|DeepYomiData|ReadingLabData|"
    r"library|windows-terms\.txt|(?:chat-instructions|auth|tokens?|credentials|provider|cli-check|generation(?:-\w+)?|"
    r"location|reflection|topics|metadata)\.json|[^/]+\.(?:log|key|pfx|p12|sqlite\w*))($|/)"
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


def check(archives=False):
    counts, hits = Counter(), set()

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
                hits.add((scope, label, name))
        if scope in {"working", "blob", "commit", "tag"} and b"\0" not in data:
            for match in EMAIL.finditer(data):
                if match.group() == PUBLIC_CONTACT:
                    counts["approved public contact"] += 1
                elif sha256(data).hexdigest() == CPYTHON_CREDITS:
                    counts["reviewed CPython credits"] += 1
                    break
                else:
                    hits.add((scope, "review email", name))
                    break
        if scope == "commit" and re.search(rb"(?m)^(?:author|committer) (?!DeepYomi <deepyomi@localhost>)", data):
            hits.add((scope, "review identity", name))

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

    if archives:
        dist = ROOT / "dist"
        files = sorted([*dist.glob("DeepYomi-*.zip"), *dist.glob("DeepYomi-*.tar.gz")])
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
                    for member in archive:
                        data = archive.extractfile(member).read() if member.isfile() else member.linkname.encode()
                        inspect(path.name, member.name, data)

    print("Checked:", dict(counts))
    for row in sorted(hits):
        print(*row)
    return int(bool(hits))


if __name__ == "__main__":
    raise SystemExit(check("--archives" in sys.argv[1:]))
