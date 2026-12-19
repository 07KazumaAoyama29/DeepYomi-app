"""Exchange only the synthetic two-book backup between test machines.

    python tests/check_backup_transfer.py --write windows.zip
    python tests/check_backup_transfer.py --read windows.zip --write linux.zip
    python tests/check_backup_transfer.py --read linux.zip
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from backup_archive import create_backup
from restore_archive import preview_restore, restore_backup
from test_preview_upgrade import unpack_preview, snapshot


def check(home, source, target):
    stop = threading.Event()

    def progress(*_):
        pass

    reference = unpack_preview(home)
    parent = home
    if source:
        info = preview_restore(source.absolute(), progress, stop)
        result = restore_backup(source.absolute(), home, info["token"], progress, stop)
        parent = Path(result["parent"])
        restored = snapshot(parent / "DeepYomiData")
        expected = snapshot(reference)
        assert result["report"]["healthy"] == 2
        assert restored.keys() == expected.keys()
        for name, data in expected.items():
            if name.name == "topics.json":
                topics = json.loads(data)
                for topic in topics:
                    topic.update(session=None, seen=None)
                assert json.loads(restored[name]) == topics
            else:
                assert restored[name] == data, name
        print(sys.platform, "restored both books and checked", len(expected), "files")
    if target:
        saved = create_backup(parent, home, progress, stop)
        with Path(saved["path"]).open("rb") as src, target.open("xb") as out:
            shutil.copyfileobj(src, out)
        print(sys.platform, "created", target.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--read", type=Path)
    parser.add_argument("--write", type=Path)
    args = parser.parse_args()
    if not __debug__ or not (args.read or args.write):
        parser.error("Run without -O, with --read and/or --write")
    with tempfile.TemporaryDirectory(prefix="") as tmp:
        check(Path(tmp).resolve(), args.read, args.write)
