"""Offline upgrade from the public Windows and Linux previews.

preview_2_3.json was captured once with preview.2's ReadingLab, Store and
test doubles (Fake, pdf, picture). Both commits listed in the fixture have
byte-identical reading.py and storage.py. Keep this sample frozen: rebuilding
it with the current writer would hide format regressions in shallow checkouts.
"""

import base64
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from library_check import inspect_library
from reading import ReadingLab
from storage import Store
from test_reading import Fake


def unpack_preview(parent):
    """Reconstruct the synthetic library, including empty directories."""
    sample = Path(__file__).parent / "fixtures" / "preview_2_3.json"
    root = parent / "DeepYomiData"
    root.mkdir()
    for name, value in json.loads(sample.read_text("utf-8"))["files"].items():
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Invalid fixture path")
        if value is None:
            path.mkdir(parents=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".json":
            data = json.dumps(value, ensure_ascii=False, indent=2).encode()
        elif path.suffix in {".md", ".txt"}:
            data = value.encode()
        else:
            data = base64.b64decode(value, validate=True)
        path.write_bytes(data)
    return root


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class PreviewUpgrade(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name).resolve()
        self.root = unpack_preview(self.parent)
        self.before = snapshot(self.root)
        self.config = self.parent / "location.json"
        # The installed preview already knows the folder and library ID.
        self.config.write_text(json.dumps({
            "path": str(self.parent), "id": json.loads(self.before[Path("format.json")])["id"]
        }), encoding="utf-8")

    def test_preview_open_continue_and_restore(self):
        report = inspect_library(self.parent)
        self.assertEqual(report["issues"], [])
        self.assertEqual((report["healthy"], report["topics"], report["messages"],
                          report["notes"], report["attachments"]), (2, 4, 4, 1, 2))
        lab = ReadingLab(Store(self.config), Fake())
        rows = lab.store.list_books()
        self.assertEqual([row["title"] for row in rows], ["空の観察"] * 2)
        folder = Path("library") / "空の観察"
        meta = json.loads(self.before[folder / "metadata.json"])
        bid = meta["id"]
        other, = (row["id"] for row in rows if row["id"] != bid)
        self.assertEqual(lab.get(other)["memo"], "冬の観察")
        book = lab.get(bid)
        self.assertEqual(book["topics"], json.loads(self.before[folder / "topics.json"]))
        self.assertEqual(book["reflection"], json.loads(self.before[folder / "reflection.json"]))
        self.assertEqual(book["source"], "ある夏の観察日記")
        self.assertEqual(book["memo"], "雲の色は？\n雨の理由は？\n雨は心地よい\n虹の観察")
        done, active, hidden, _ = book["topics"]
        self.assertEqual((done["state"], active["state"], hidden["hidden"]), ("完了", "議論中", True))
        old_memo = folder / "memo-history" / (done["memoVersion"] + ".md")
        self.assertEqual(self.before[old_memo].decode(), "雲の色は？\n雨の理由は？\n雨は心地よい")
        self.assertEqual(lab.store.cover(bid)[0], self.before[folder / "covers" / meta["cover"]])
        self.assertIn("Cloud-72", lab.store.read_file(bid, book["attachments"][0])[0])
        image = done["messages"][0]["files"][0]
        self.assertEqual(lab.store.read_file(bid, image)[1].read_bytes(),
                         self.before[folder / "attachments" / image["id"]])
        self.assertEqual(book["output"], "### 雲の色は？\n\n初稿\n第二稿")
        self.assertEqual(book["links"][done["id"]]["line"], "### 雲の色は？")
        self.assertEqual(snapshot(self.root), self.before)

        # Follow the editor's save -> preview -> restore flow across versions.
        def request(action, **fields):
            return lab.dispatch(action, dict(id=bid, **fields))

        first, = (v["id"] for v in request("backups")["backups"]
                  if request("preview", backup=v["id"])["output"].endswith("初稿"))
        updated = book["output"] + "\n新版で追記"
        saved = request("save", output=updated, revision=book["revision"], links=book["links"])
        lab = ReadingLab(Store(self.config), Fake())
        self.assertEqual(lab.get(bid)["output"], updated)
        preview = request("preview", backup=first)
        self.assertEqual(preview, dict(output="### 雲の色は？\n\n初稿", links=book["links"]))
        request("save", revision=saved["revision"], **preview)
        lab = ReadingLab(Store(self.config), Fake())
        self.assertEqual(lab.get(bid)["output"], preview["output"])
        self.assertEqual(request("preview", backup=saved["revision"]),
                         dict(output=updated, links=book["links"]))
        self.assertEqual(inspect_library(self.parent), report)
        for path, data in self.before.items():
            if path != folder / "output.md":
                self.assertEqual((self.root / path).read_bytes(), data, path)

    def test_copy_resumes_without_original_settings_or_ai_session(self):
        parent = self.parent / "別の保存先"
        shutil.copytree(self.root, parent / "DeepYomiData")
        config = parent / "new-settings" / "location.json"
        lab = ReadingLab(Store(config), Fake())
        lab.store.configure(str(parent))
        books = [lab.get(row["id"]) for row in lab.store.list_books()]
        self.assertCountEqual([b["memo"] for b in books], ["冬の観察", "雲の色は？\n雨の理由は？\n雨は心地よい\n虹の観察"])
        book, = (b for b in books if b["topics"])
        self.assertEqual(snapshot(parent / "DeepYomiData"), self.before)
        active = book["topics"][1]
        lab.dispatch("send", dict(id=book["id"], topic=active["id"], text="雨粒の続きを話したい",
                                  revision=book["revision"], fresh=True))
        deadline = time.monotonic() + 5
        while lab.jobs and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(lab.jobs)
        prompt, params = lab.ai.calls[0]
        self.assertIsNone(params["session"])
        self.assertIn("雨粒はなぜ落ちる？", prompt)
        resumed = ReadingLab(Store(config), Fake()).get(book["id"])
        messages = resumed["topics"][1]["messages"]
        self.assertEqual(messages[:-2], active["messages"])
        self.assertEqual(messages[-2]["text"], "雨粒の続きを話したい")
        self.assertEqual(messages[-1]["status"], "done")
        self.assertEqual(resumed["reflection"], book["reflection"])
        self.assertEqual(snapshot(self.root), self.before)
