"""Offline application-level checks for consent, refusal handling and citations."""
import tempfile
from pathlib import Path
import time
import unittest
from unittest.mock import Mock, patch

from ai_errors import AIError, blocked
from reading import ReadingLab
from send_review import evidence
from test_reading import build, Fake
from test_storage import pdf, picture, file


URL = "https://example.org/reading"
SOURCE = dict(url=URL, finalUrl=URL+"?private-redirect", fetchedAt="2026-12-30T00:00:00Z",
              kind="html", text="第一章　雲の上には青空が広がる。未引用の文。", notice="抄録の可能性")


class SendReviewTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lab, self.bid = build(Path(folder.name))
        self.book = self.call("generate")
        self.call("saveReflection", revision=0, workRating=4, experienceRating=5, impression="感想")
        self.tid = self.book["topics"][0]["id"]
        self.req = dict(text="背景を考える", topic=self.tid, revision=self.book["revision"])

    def call(self, action, **kw):
        return self.lab.dispatch(action, dict(id=self.bid, **kw))

    def wait(self):
        for _ in range(300):
            topic = self.call("book")["topics"][0]
            if not topic["busy"]:
                return topic["messages"]
            time.sleep(.01)
        self.fail("reply did not complete")

    def test_url_saved_separately_opt_in_and_citation(self):
        other = dict(SOURCE, url=URL+"/2", text="別の本文")
        with patch("url_source.fetch_source", return_value=SOURCE) as fetch:
            item = self.call("fetchSource", url=URL)
            self.call("saveBook", urls=URL+"\n"+other["url"], memo="雲", urlSources=[item,other])
            book = self.call("saveBook", memo="変更")
            self.assertEqual(book["urlSources"], [SOURCE, other])
            self.assertNotIn("未引用", str(self.lab.reflection_input(book)))
            preview = self.call("previewSend", **self.req, material=True)
            self.assertNotIn("未引用", preview["prompt"])
            fetch.assert_called_once_with(URL)
        ask = self.lab.ai.ask = Mock(return_value="【資料1「雲の上には青空」】【資料1「誤った記述です」】")
        review = self.call("send", **self.req, sourceUrls=[URL])["reviewRequired"]
        ask.assert_not_called()
        self.assertFalse(self.wait())
        self.assertIn("未引用", review["prompt"])
        self.assertNotIn("private-redirect", review["prompt"])
        self.assertNotIn("別の本文", review["prompt"])
        self.assertEqual(review["total"], len(review["prompt"]))
        self.call("send", **self.req, sourceUrls=[URL], reviewToken=review["token"])
        question, answer = self.wait()
        self.assertEqual(ask.call_args.args[0], review["prompt"])
        self.assertNotIn("prompt",question["sentScope"])
        self.assertEqual([x["quote"] for x in answer["evidenceMatches"]], ["雲の上には青空"])
        self.assertEqual(answer["evidenceMatches"][0]["offset"],5)
        self.assertNotIn("未引用", self.call("previewSend", **self.req)["prompt"])
        self.assertFalse(evidence("【資料2「雲の上には青空」】", [(URL,SOURCE["text"])]))

    def test_stale_or_missing_url_and_overflow_are_not_sent(self):
        self.call("saveBook", urls=URL, memo="雲", urlSources=[SOURCE])
        req = dict(self.req,sourceUrls=[URL])
        review = self.call("previewSend",**req)
        self.call("saveBook", memo="雲", urlSources=[dict(SOURCE,text="変更された本文")])
        with self.assertRaisesRegex(ValueError, "確認後"):
            self.call("send",**req,reviewToken=review["token"])
        self.call("saveBook", memo="雲", urlSources=[dict(SOURCE,text="文"*1_000_000)])
        with self.assertRaisesRegex(AIError,"1,000,000"):
            self.call("send",**req)
        self.call("saveBook",memo="雲",urlSources=[])
        with self.assertRaisesRegex(ValueError,"URL本文"):
            self.call("send",**req)
        with self.assertRaises(ValueError):
            self.call("saveBook",memo="雲",urlSources=[SOURCE,SOURCE])
        self.assertFalse(self.lab.ai.calls)

    def test_attachment_preview_is_local_and_cancel_does_not_leak_files(self):
        folder = self.lab.store._folder(self.bid) / "attachments"
        req = dict(self.req, files=[pdf(),picture("PNG")], reviewBeforeSend=True)
        review = self.call("send",**req)["reviewRequired"]
        self.assertEqual(dict(review,repeated=False),self.call("previewSend",**req))
        self.assertIn("Cloud-72", review["prompt"])
        self.assertEqual(len(review["images"]),1)
        self.assertFalse(list(folder.iterdir()))
        self.assertFalse(self.wait())
        with self.assertRaises(ValueError):
            self.call("send",**dict(req,files=[pdf()]), reviewToken=review["token"])
        self.assertFalse(list(folder.iterdir()))
        self.call("send",**req,reviewToken=review["token"])
        self.wait()
        self.assertEqual(len(list(folder.iterdir())),3)
        self.assertTrue(self.lab.ai.calls[0][1]["images"][0].is_file())

    def test_policy_refusal_protects_book_across_restart_and_excludes_replay(self):
        ask = self.lab.ai.ask = Mock(side_effect=blocked("模擬",explicit=True))
        req = dict(self.req,files=[file("private.txt",b"rejected-upload")])
        self.call("send",**req)
        q,a = self.wait()
        self.assertEqual(a["failure"]["code"],"policy_blocked")
        self.lab = ReadingLab(self.lab.store, Fake())
        with self.assertRaises(AIError):
            self.call("send",**self.req,retry=True)
        with self.assertRaises(AIError):
            self.call("send",**req)
        ask.assert_called_once()
        book = self.call("book")
        self.assertTrue(book["policyProtected"])
        self.assertNotIn("rejected-upload",str(self.lab.reflection_input(book)))
        self.assertNotIn(q["text"],str(self.lab.reflection_input(book)))
        self.assertFalse(self.call("add",title="別の問い")["topics"][-1]["score"])
        with self.assertRaises(ValueError):
            self.call("suggest", topic=self.tid,mid=q["id"])
        self.assertIn("warning", self.call("reviewRelated",topic=self.tid))
        self.assertIn("reviewRequired",self.call("generate"))
        next_req = dict(self.req,text="新しい質問",material=True)
        review = self.call("send",**next_req)["reviewRequired"]
        self.assertNotIn(q["text"],review["prompt"])
        self.assertNotIn("rejected-upload",review["prompt"])
        self.assertFalse(self.lab.ai.calls)
        self.call("send",**next_req,reviewToken=review["token"])
        self.wait()
        self.assertEqual(len(self.lab.ai.calls),1)
        self.assertIsNone(self.lab.ai.calls[0][1]["session"])

    def test_refused_generation_does_not_repeat_or_trigger_scoring(self):
        ask = self.lab.ai.ask = Mock(side_effect=blocked("模擬"))
        with self.assertRaises(AIError):
            self.call("generate")
        self.lab = ReadingLab(self.lab.store, Fake())
        self.lab.ai.ask = ask
        self.call("saveBook", memo=self.book["memo"])
        with self.assertRaises(AIError):
            self.call("generate")
        self.call("add",title="手動")
        ask.assert_called_once()
        self.assertIn("reviewRequired",self.call("generate"))

    def test_old_explicit_policy_error_only(self):
        self.lab.ai.ask = Mock(side_effect=AIError("invalid_prompt","Codex が利用ポリシーに抵触する可能性を検出"))
        self.call("send",**self.req)
        self.wait()
        with self.assertRaises(AIError):
            self.call("send",**self.req,retry=True)
        self.assertTrue(self.call("book")["policyProtected"])
