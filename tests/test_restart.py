"""Run two distinct Python processes against an isolated, newly created test library."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_reading import build, Fake, ReadingLab, Store, time


def run(root, phase):
    if phase == "write":
        lab, bid = build(root)
        book = lab.dispatch("generate", dict(id=bid))
        for i, name in enumerate(("A","B")):
            t = book["topics"][i]
            lab.dispatch("send",dict(id=bid,topic=t["id"],revision=book["revision"],text=name))
            for _ in range(300):
                if not lab.jobs:
                    break
                time.sleep(.01)
            if lab.jobs:
                raise RuntimeError
        lab.dispatch("save",dict(id=bid,revision=book["revision"],output="本人の原稿"))
    else:
        lab = ReadingLab(Store(root/"setting.json"), Fake())
        bid = lab.status()["books"][0]["id"]
        b = lab.dispatch("book",dict(id=bid))
        result = [b["output"],b["memo"]]
        for t in b["topics"][:2]:
            result.append([t["state"],t["messages"][0]["text"],t["messages"][1]["status"],t["session"]])
        lab.dispatch("save",dict(id=bid,revision=b["revision"],output=b["output"]+"の続き"))
        result.append(lab.dispatch("book",dict(id=bid))["output"])
        print(json.dumps(result))


class Restart(unittest.TestCase):
    def test_08_process_restart(self):
        with tempfile.TemporaryDirectory() as d:
            for phase in ("write","resume"):
                p = subprocess.run([sys.executable, __file__, d, phase], capture_output=True,
                                   cwd=Path(__file__).resolve().parents[1],
                                   env=dict(os.environ,PYTHONPATH=str(Path(__file__).resolve().parents[1] / "app")),
                                   timeout=15)
                self.assertEqual(p.returncode,0,p.stderr)
            output,memo,a,b,resumed = json.loads(p.stdout)
            self.assertEqual(output,"本人の原稿")
            self.assertIn("雲の色は？",memo)
            self.assertEqual(a[:3],["議論中","A","done"])
            self.assertEqual(b[:3],["議論中","B","done"])
            self.assertNotEqual(a[3],b[3])
            self.assertEqual(resumed,"本人の原稿の続き")


if __name__ == "__main__":
    run(Path(sys.argv[1]),sys.argv[2])
