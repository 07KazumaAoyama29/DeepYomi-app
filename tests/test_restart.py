"""Run two distinct Python processes against an isolated, newly created test library."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_reading import build, Fake, ReadingLab, Store, time


QUESTION = "夕立の前兆は？"
PARTIAL = "応答途中の未確定テキスト"
CRASH_EXIT = 37


def wait_for_reply(lab):
    for _ in range(300):
        if not lab.jobs:
            return
        time.sleep(.01)
    raise RuntimeError("応答が終了しませんでした。")


def run(root, phase):
    if phase == "crash":
        lab, bid = build(root)
        book = lab.dispatch("generate", dict(id=bid))
        request = dict(id=bid, topic=book["topics"][0]["id"], revision=book["revision"])
        # A previously completed turn gives the second turn a real session to invalidate.
        lab.dispatch("send", dict(request, text="先の質問"))
        wait_for_reply(lab)

        def crash_during_reply(prompt, *, emit, session, **options):
            if not session:
                raise RuntimeError("セッションがありません。")
            emit("session", session)
            emit("text", PARTIAL)
            os._exit(CRASH_EXIT)  # Skip both the final save and normal shutdown.

        lab.ai.ask = crash_during_reply
        lab.dispatch("send", dict(request, text=QUESTION))
        wait_for_reply(lab)
        raise RuntimeError("強制終了を再現できませんでした。")
    elif phase == "write":
        lab, bid = build(root)
        book = lab.dispatch("generate", dict(id=bid))
        for i, name in enumerate(("A","B")):
            t = book["topics"][i]
            lab.dispatch("send",dict(id=bid,topic=t["id"],revision=book["revision"],text=name))
            wait_for_reply(lab)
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
    def child(self, folder, phase, expected=0):
        root = Path(__file__).resolve().parents[1]
        p = subprocess.run([sys.executable, __file__, folder, phase], capture_output=True,
                           cwd=root, env=dict(os.environ, PYTHONPATH=str(root / "app")), timeout=15)
        self.assertEqual(p.returncode, expected, p.stderr)
        return p.stdout

    def test_crash_after_first_chunk_requires_manual_retry(self):
        with tempfile.TemporaryDirectory() as d:
            self.child(d, "crash", CRASH_EXIT)
            lab = ReadingLab(Store(Path(d) / "setting.json"), Fake())
            bid = lab.status()["books"][0]["id"]
            book = lab.dispatch("book", dict(id=bid))
            topic = book["topics"][0]
            self.assertFalse(topic["busy"])
            self.assertIsNone(topic["session"])
            user, failed = topic["messages"][-2:]
            self.assertEqual((user["role"], user["text"]), ("user", QUESTION))
            self.assertEqual((failed["status"], failed["text"]), ("failed", PARTIAL))
            self.assertEqual(failed["failure"]["code"], "interrupted")
            self.assertTrue(failed["failure"]["uncertain"])
            self.assertFalse(lab.jobs)
            self.assertEqual(lab.ai.calls, [])

            lab.dispatch("send", dict(id=bid, topic=topic["id"], revision=book["revision"],
                                      retry=True, retryMessage=failed["id"]))
            wait_for_reply(lab)
            (prompt, params), = lab.ai.calls
            self.assertIsNone(params["session"])
            self.assertIn("先の質問", prompt)
            self.assertEqual(prompt.count(QUESTION), 1)
            self.assertNotIn(PARTIAL, prompt)
            messages = lab.dispatch("book", dict(id=bid))["topics"][0]["messages"]
            self.assertEqual(len(messages), 4)
            self.assertEqual(messages[-2]["id"], user["id"])
            self.assertEqual(messages[-2]["failedAttempts"], [failed])
            self.assertEqual(messages[-1]["status"], "done")

    def test_08_process_restart(self):
        with tempfile.TemporaryDirectory() as d:
            self.child(d, "write")
            output,memo,a,b,resumed = json.loads(self.child(d, "resume"))
            self.assertEqual(output,"本人の原稿")
            self.assertIn("雲の色は？",memo)
            self.assertEqual(a[:3],["議論中","A","done"])
            self.assertEqual(b[:3],["議論中","B","done"])
            self.assertNotEqual(a[3],b[3])
            self.assertEqual(resumed,"本人の原稿の続き")


if __name__ == "__main__":
    run(Path(sys.argv[1]),sys.argv[2])
