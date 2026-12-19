import base64
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
from urllib.error import HTTPError
from uuid import uuid4

from ai_errors import AIError
from reading import ReadingLab, Stopped, make_message
from server import create_server
from storage import Store


class Fake:
    models = [dict(id="検証用A", default="low", efforts=["low", "high"]),
              dict(id="検証用B", default="high", efforts=["high"])]
    notice = "ダミー検証・外部送信なし"

    def __init__(self):
        self.calls = []
        self.mode = ""

    def ask(self, prompt, **params):
        if params.get("schema"):
            self.last_structured = params
            field = next(iter(params["schema"]["properties"]))
            if field == "score":
                return {"score": 3}
            if field == "title":
                return {"title": "新たな視点は？"}
            return {"topics": [dict(q,rationale="引用からの理由",focus="検討する条件") for q in [
                dict(title="雲の色は？", origin="self", score=4, evidence="雲の色は？"),
                dict(title="雨の理由は？", origin="self", score=5, evidence="雨の理由は？"),
                dict(title="雨が心地よいのはなぜ？", origin="ai", score=2, evidence="雨は心地よい"),
                dict(title="他の惑星ではどうか？", origin="proposal", score=1, evidence="雲の色は？"),
                dict(title="架空", origin="ai", score=3, evidence="存在しない文章")]]}
        self.calls.append((prompt, params))
        if self.mode == "fail":
            raise ValueError("セッション消失")
        emit = params["emit"]
        emit("session", params["session"] or uuid4().hex)
        emit("text", "途中")
        if self.mode == "wait" or "停止テスト" in prompt.split("今回の発言\n")[-1]:
            if params["stop"].wait(8):
                raise Stopped
        return "検証用の**回答**　$x^2 + y^2$\n\n" + chr(96)*3 + "python\nprint(123)\n" + chr(96)*3


def build(path):
    store = Store(path / "setting.json")
    lab = ReadingLab(store, Fake())
    lab.dispatch("configure", {"path":str(path)})
    b = lab.dispatch("saveBook", dict(title="空の観察", memo="雲の色は？\n雨の理由は？\n雨は心地よい"))
    return lab, b["id"]


class AppTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.lab, self.bid = build(self.path)
        b = self.req("generate")
        self.a, self.b = [t["id"] for t in b["topics"][:2]]

    def req(self, action, **data):
        return self.lab.dispatch(action, dict(id=self.bid, **data))

    def send(self, topic, text, **extra):
        rev = self.req("book")["revision"]
        return self.req("send", topic=topic, revision=rev, text=text, **extra)

    def wait(self, index=0):
        for _ in range(300):
            t = self.req("book")["topics"][index]
            if not t["busy"]:
                return t
            time.sleep(.01)
        self.fail("応答待ち")

    def test_million_character_limit_includes_instructions_and_metadata(self):
        initial = self.req("book")
        self.send(self.a, "問")
        self.wait()
        overhead = len(self.lab.ai.calls[-1][0]) - 1
        self.lab.store.save_topics(self.bid, initial["topics"])
        text = "文" * (1_000_000 - overhead)
        with self.assertRaisesRegex(AIError, "1,000,000字") as rejected:
            self.send(self.a, text + "余")
        self.assertEqual(rejected.exception.details(), dict(
            code="input_too_long", recovery="reduce_input", uncertain=False, limit=1_000_000))
        self.assertEqual(len(self.lab.ai.calls), 1)
        self.assertFalse(self.req("book")["topics"][0]["messages"])
        self.assertNotIn("warning", self.send(self.a, text))
        self.wait()
        prompt = self.lab.ai.calls[-1][0]
        self.assertEqual(len(prompt), 1_000_000)
        self.assertTrue(prompt.endswith(text))

    def test_generation_uses_same_million_character_limit(self):
        calls = []
        def ask(prompt, **params):
            calls.append(prompt)
            return dict(topics=[])
        self.lab.ai.ask = ask
        memo = "日本語" * 50_000
        self.req("saveBook", title="本", memo=memo)
        self.req("generate")
        self.assertIn(memo, calls[0])
        self.req("saveBook", title="本", memo="文" * 1_000_000)
        with self.assertRaisesRegex(ValueError, "1,000,000字"):
            self.req("generate")
        self.assertEqual(len(calls), 1)
        result = self.req("add", title="新しい問い")
        self.assertIn("100万文字", result["warning"])
        self.assertIn("未評価", result["warning"])
        self.assertNotIn("warning", self.req("book"))
        self.assertEqual(len(calls), 1)

    def test_codex_resumes_long_thread_and_bounds_only_new_thread_replay(self):
        book = self.req("book")
        topic = book["topics"][0]
        session = uuid4().hex
        topic.update(session=session, seen=book["revision"])
        for i in range(52):
            topic["messages"].extend([make_message("user", f"第{i}問"),
                                      make_message("assistant", "答" * 20_000)])
        self.lab.store.save_topics(self.bid, book["topics"])
        self.send(self.a, "続きの質問")
        self.wait()
        prompt, params = self.lab.ai.calls[-1]
        self.assertEqual(params["session"], session)
        self.assertNotIn("この議題の過去の確定発言", prompt)
        response = self.send(self.a, "再開", fresh=True)
        self.assertIn("100万文字", response["warning"])
        self.assertIn("直近", response["warning"])
        result = self.wait()
        self.assertNotIn("warning", self.req("book"))
        prompt, params = self.lab.ai.calls[-1]
        self.assertIsNone(params["session"])
        self.assertGreater(len(prompt), 970_000)
        self.assertLessEqual(len(prompt), 1_000_000)
        self.assertNotIn("第0問", prompt)
        self.assertIn("第51問", prompt)
        self.assertIn("続きの質問", prompt)
        self.assertIn("件を参照", result["messages"][-1]["text"])
        self.assertEqual(result["messages"][0]["text"], "第0問")
        self.assertEqual(len(result["messages"]), 108)

    def test_chat_instructions_saved_across_topics_and_restart(self):
        rule = "反例を挙げる。\n根拠も添える。"
        self.assertEqual(self.req("chatInstructions"), {"text": ""})
        self.req("saveChatInstructions", text=rule, previous="")
        self.lab = ReadingLab(Store(self.path / "setting.json"), Fake())
        self.assertEqual(self.req("chatInstructions"), {"text": rule})
        for index, topic in enumerate([self.a, self.b]):
            self.send(topic, "質問", style="critique")
            self.wait(index)
            prompt = self.lab.ai.calls[-1][0]
            self.assertEqual(prompt.count(rule), 1)
            self.assertIn("反論・批判", prompt)
        self.assertNotIn(rule, str(self.req("book")))
        with self.assertRaisesRegex(ValueError, "別の画面"):
            self.req("saveChatInstructions", text="古いタブ", previous="")
        self.req("saveChatInstructions", text="  ", previous=rule)
        self.send(self.a, "続き")
        self.wait()
        prompt, params = self.lab.ai.calls[-1]
        self.assertTrue(params["session"])
        self.assertNotIn(rule, prompt)
        self.assertIn("指定なし", prompt)

    def test_style_per_turn(self):
        self.send(self.a,"反例は？",style="critique")
        self.assertEqual(self.wait()["messages"][0]["style"],"critique")
        self.assertIn("反論・批判",self.lab.ai.calls[-1][0])
        self.send(self.b,"続き")
        self.wait(1)
        self.assertIn("標準。",self.lab.ai.calls[-1][0])
        with self.assertRaises(ValueError):
            self.send(self.a,"無効",style="unknown")

    def test_chat_prefers_low_when_supported(self):
        self.lab.ai.models = [dict(id="Astra", default="medium", efforts=["low","medium"])]
        t = self.req("add",title="新しい問い")["topics"][-1]
        self.assertEqual(t["effort"],"low")
        self.lab.ai.models = [dict(id="B", default="medium", efforts=["medium"])]
        t = self.req("add",title="別の問い")["topics"][-1]
        self.assertEqual(t["effort"],"medium")

    def test_selected_skill_only(self):
        from unittest.mock import patch
        with patch("chat_skills.roots",return_value={"Test":self.path}):
            folder = self.path / "example"
            folder.mkdir()
            (folder/"SKILL.md").write_text("unique-guidance",encoding="utf8")
            self.assertEqual(self.lab.status()["skills"],["Test / example"])
            self.send(self.a,"質問",skill="Test / example")
            self.assertEqual(self.wait()["messages"][0]["text"],"質問")
            self.assertIn("unique-guidance",self.lab.ai.calls[-1][0])
            self.send(self.a,"続き")
            self.wait()
            self.assertNotIn("unique-guidance",self.lab.ai.calls[-1][0])
            with self.assertRaises(ValueError):
                self.send(self.a,"不正",skill="../outside")
            self.assertEqual(len(self.lab.ai.calls),2)

    def test_generation_duplicates(self):
        self.req("update", topic=self.a, title="改名後", hidden=True)
        calls = []
        def ask(prompt, **params):
            calls.append(prompt)
            return dict(topics=[dict(title=title, origin="proposal", score=3, evidence="雲の色は？",rationale="比較",focus="条件")
                                for title in ("雲の色は何色ですか？", "雲の色は何色でしょうか？",
                                              "改名後ですか？", "雲の色は？", "雲の色が変わる条件は？")])
        self.lab.ai.ask = ask
        result = self.req("generate")
        self.assertEqual(len(calls), 1)
        self.assertIn("改名後", calls[0])
        self.assertIn('"既存": ["改名後", "雲の色は？"', calls[0])
        self.assertEqual([t["title"] for t in result["topics"][4:]],
                         ["雲の色は何色ですか？", "雲の色が変わる条件は？"])

    def test_review_and_limits(self):
        prefs = dict(model="", effort="", amount=5, memoPercent=0, review=False,
                     reviewModel="検証用B", reviewEffort="high")
        self.req("setGeneration", **prefs)
        self.assertFalse(self.lab.status()["generation"]["review"])
        self.send(self.a, "例の質問")
        self.wait()
        self.req("update", topic=self.a, state="完了")
        self.req("update", topic=self.b, hidden=True)
        calls = []
        def ask(prompt, **params):
            calls.append((prompt,params))
            if "matches" in params["schema"]["properties"]:
                return dict(matches=[dict(index=i,reason="検討済み") for i in (0,0,-1,99)])
            return dict(topics=[dict(title="別の疑問",origin="self",score=4,evidence="雨の理由は？")] +
                        [dict(title=f"候補{i}",origin="proposal",score=3,evidence="雨の理由は？",rationale="理由",focus="目的") for i in range(9)])
        self.lab.ai.ask = ask
        self.assertEqual(self.req("reviewRelated",topic=self.a)["matches"],[])
        self.assertFalse(calls)
        prefs["review"] = True
        self.req("setGeneration", **prefs)
        matches = self.req("reviewRelated",topic=self.a)["matches"]
        self.assertEqual(len(matches),1)
        prompt,opts = calls[0]
        self.assertEqual((opts["model"],opts["effort"]),("検証用B","high"))
        self.assertNotIn("雨の理由は？",prompt)
        self.assertIn("例の質問",prompt)
        self.assertEqual(self.req("book")["topics"][2]["state"],"未着手")
        self.req("update",topic=matches[0]["id"],state="議論中")
        with self.assertRaises(ValueError):
            self.req("update",topic=matches[0]["id"],reviewTitle=matches[0]["title"],state="完了")
        added = self.req("generate")["topics"][4:]
        self.assertEqual(len(added),5)
        self.assertTrue(all(t["origin"] == "proposal" for t in added))
        self.assertNotIn("model",calls[-1][1])

    def test_independent_preferences(self):
        review = dict(review=False,reviewModel="検証用B",reviewEffort="high")
        gen = dict(model="検証用A",effort="low",amount=20,memoPercent=25)
        self.req("setGeneration",scope="review",**review)
        self.req("setGeneration",scope="generation",**gen)
        self.assertEqual(self.lab.status()["generation"], review | gen)
        review["review"] = True
        self.req("setGeneration",scope="review",**review)
        self.assertEqual(self.lab.status()["generation"], review | gen)

    def test_generation_preferences(self):
        self.assertNotIn("model",self.lab.ai.last_structured)
        prefs = dict(model="検証用B",effort="high")
        self.req("setGeneration",**prefs)
        self.lab = ReadingLab(Store(self.path/"setting.json"),Fake())
        self.assertEqual(self.lab.status()["generation"],prefs)
        with self.assertRaises(ValueError):
            self.req("setGeneration",model="検証用B",effort="low")
        self.req("generate")
        for key,value in prefs.items():
            self.assertEqual(self.lab.ai.last_structured[key],value)
        self.send(self.a,"独立した設定")
        self.wait()
        self.assertEqual(self.lab.ai.calls[-1][1]["model"],"検証用A")
        self.req("setGeneration",model="",effort="")
        self.req("generate")
        self.assertNotIn("model",self.lab.ai.last_structured)

    def test_01_03_07_12_13(self):
        first = self.req("book")
        self.assertEqual(len(first["topics"]),4)
        for t in first["topics"]:
            self.assertEqual((t["rationale"],t["focus"]),("引用からの理由","検討する条件"))
            self.assertIn(t["evidence"],first["memo"])
        self.assertFalse(self.lab.ai.calls)
        self.assertTrue(all(not t["messages"] and not t["session"] and t["state"]=="未着手" for t in first["topics"]))
        self.send(self.a,"A")
        a = self.wait()
        self.req("update", topic=self.a, title="変更後", state="保留", hidden=True)
        self.req("saveBook", memo="雨の理由は？\nメモ更新", files=[dict(name="参考.md",data="YWJj")])
        b = self.req("generate")
        self.assertEqual(len(b["topics"]),4)
        self.assertNotEqual(a["memoVersion"],b["memoVersion"])
        self.assertEqual(b["topics"][0]["evidence"],"雲の色は？")
        self.req("update", topic=self.a, hidden=False, state="完了")
        self.send(self.a,"続き",material=True)
        t = self.wait()
        self.assertEqual((t["id"],t["title"],len(t["messages"]),t["state"]), (self.a,"変更後",4,"議論中"))
        self.assertIn("メモ更新",self.lab.ai.calls[-1][0])
        self.assertIn("abc",self.lab.ai.calls[-1][0])

    def test_04_06_08_15(self):
        self.send(self.a,"一つ目")
        a = self.wait()
        r = self.req("save",output="考察の更新",revision=self.req("book")["revision"])
        self.send(self.b,"固有のB発言")
        b = self.wait(1)
        self.assertNotEqual(a["session"],b["session"])
        self.send(self.a,"二つ目")
        self.wait()
        prompt, params = self.lab.ai.calls[-1]
        self.assertIn("考察の更新",prompt)
        self.assertNotIn("固有のB発言",prompt)
        self.assertEqual(params["session"],a["session"])
        self.send(self.a,"別の議論",ref=self.b)
        self.assertIn("雨の理由は？",self.wait()["messages"][-1]["text"])
        self.assertIn("固有のB発言", self.lab.ai.calls[-1][0])
        self.assertNotIn("考察の更新", self.lab.ai.calls[-1][0])
        self.lab = ReadingLab(Store(self.path/"setting.json"),Fake())
        self.assertEqual(self.req("book")["output"],"考察の更新")
        self.assertEqual(len(self.wait()["messages"]),6)
        self.req("save", output="", **r)
        self.send(self.a,"空ですか")
        self.wait()
        self.assertIn('空も反映）": ""',self.lab.ai.calls[-1][0])
        other = self.lab.dispatch("saveBook",dict(title="別資料",memo="秘密"))
        other = self.lab.dispatch("add",dict(id=other["id"],title="別資料の問い"))
        with self.assertRaises(ValueError):
            self.send(self.a,"別資料",ref=other["topics"][0]["id"])

    def test_export_notes_and_guard_rename(self):
        rev = self.req("book")["revision"]
        self.req("save",output="### 考察\n自分の意見",revision=rev)
        self.assertEqual(self.req("downloadNotes"),dict(title="空の観察",output="### 考察\n自分の意見"))
        for request in [dict(path=self.lab.store.path),dict(path="別の場所",confirmed=True)]:
            with self.assertRaises(ValueError):
                self.req("renameFolders",**request)
        self.assertEqual(self.req("renameFolders",path=self.lab.store.path,confirmed=True)["renamed"],0)

    def test_checkpoint_coalesces_chunks_and_keeps_other_topics(self):
        arrived, resume, finish, saved = (threading.Event() for _ in range(4))
        def stream(prompt, *, emit, **params):
            emit("text", "先頭")
            arrived.set()
            resume.wait(5)
            for i in range(10):
                emit("text", f"先頭から{i}")
            finish.wait(5)
            return "完成"
        save_partial = self.lab.store.save_partial
        def save(*args):
            save_partial(*args)
            if args[-1] == "先頭から9":
                saved.set()
        self.lab.ai.ask = stream
        with patch("reading.CHECKPOINT_INTERVAL", .15), patch.object(self.lab.store, "save_partial", side_effect=save) as checkpoint:
            self.send(self.a, "確認")
            try:
                self.assertTrue(arrived.wait(3))
                first = self.lab.store.get(self.bid)["topics"][0]["messages"][-1]
                self.assertEqual((first["text"],first["status"]), ("先頭","running"))
                self.req("update", topic=self.b, title="別の問いに変更")
                resume.set()
                self.assertTrue(saved.wait(3))
                topics = self.lab.store.get(self.bid)["topics"]
                self.assertEqual(topics[0]["messages"][-1]["text"], "先頭から9")
                self.assertIn("別の問いに変更", topics[1]["title"])
                self.assertLessEqual(checkpoint.call_count, 3)
            finally:
                resume.set()
                finish.set()
                result = self.wait()
        self.assertEqual(result["messages"][-1]["text"], "完成")
        with self.assertRaises(ValueError):
            save_partial(self.bid, self.a, first["id"], "遅れて来た断片")
        self.assertEqual(self.wait()["messages"][-1]["text"], "完成")

    def test_checkpoint_io_error_does_not_repeat_or_abort_request(self):
        with patch.object(self.lab.store, "save_partial", side_effect=OSError) as write:
            self.send(self.a, "質問")
            result = self.wait()
        write.assert_called_once()
        self.assertEqual(len(self.lab.ai.calls), 1)
        self.assertEqual(result["messages"][-1]["status"], "done")

    def test_transient_final_write_error_retries_storage_only(self):
        original = self.lab.store.save_topics
        failed = threading.Event()
        def fail_once(bid, topics):
            if not topics[0]["busy"] and not failed.is_set():
                failed.set()
                raise OSError("一時的な保存失敗")
            original(bid, topics)
        with patch.object(self.lab.store, "save_topics", side_effect=fail_once):
            self.send(self.a, "一度だけ")
            self.assertTrue(failed.wait(3))
            result = self.wait()
        self.assertEqual(result["messages"][-1]["status"], "done")
        self.assertIn("検証用の",result["messages"][-1]["text"])
        self.assertEqual(len(self.lab.ai.calls), 1)
        self.assertFalse(self.lab.unsaved_replies)
        self.assertEqual(self.lab.store.get(self.bid)["topics"][0], result)

    def test_retry_uses_saved_options_and_excludes_partial_answer(self):
        self.send(self.b, "参照したい別議題の発言")
        self.wait(1)
        self.req("saveBook", title="本", memo="メモ", source="送らない本文")
        file = dict(name="引用.txt",data=base64.b64encode(b"ATTACH-ONCE").decode())
        fail = self.lab.ai.ask
        def interrupt(prompt, *, emit, **params):
            emit("session", "unfinished-thread")
            emit("text", "未完了の回答")
            raise AIError("network", "中断", uncertain=True)
        self.lab.ai.ask = interrupt
        with patch("chat_skills.guidance", side_effect=lambda s: "指示A" if s=="skill-A" else ""):
            self.send(self.a,"質問を再試行",style="critique",ref=self.b,material=False,files=[file],skill="skill-A")
            interrupted = self.wait()
            self.assertIsNone(interrupted["session"])
            original, failed = interrupted["messages"]
            self.lab.ai.ask = fail
            self.send(self.a,"",retry=True,retryMessage=failed["id"],style="standard",material=True,files=[file])
            result = self.wait()
        prompt, params = self.lab.ai.calls[-1]
        self.assertIsNone(params["session"])
        for text in ("質問を再試行", "ATTACH-ONCE", "指示A", "反論・批判", "参照したい別議題の発言"):
            self.assertEqual(prompt.count(text), 1)
        for text in ("送らない本文", "未完了の回答"):
            self.assertNotIn(text, prompt)
        self.assertEqual(len(result["messages"]), 2)
        self.assertEqual(result["messages"][0], dict(original, failedAttempts=[failed]))

    def test_10_retry(self):
        self.lab.ai.mode = "fail"
        self.send(self.a,"質問")
        failed = self.wait()["messages"][-1]
        self.assertEqual(failed["status"],"failed")
        self.lab.ai.mode = ""
        with self.assertRaisesRegex(ValueError, "対象が変わり"):
            self.send(self.a,"",retry=True,retryMessage="old")
        self.send(self.a,"",retry=True,fresh=True,retryMessage=failed["id"])
        self.assertEqual(len(self.wait()["messages"]),2)
        self.assertEqual(self.wait()["messages"][0]["failedAttempts"][0]["status"],"failed")
        self.assertIsNone(self.lab.ai.calls[-1][1]["session"])
        with self.assertRaises(ValueError):
            self.req("send",topic=self.a,revision="stale",text="送信不可")
        self.assertEqual(len(self.lab.ai.calls),2)

    def test_14_18(self):
        self.send(self.a,"質問",files=[dict(name="添付.txt",data=base64.b64encode(b"local-only").decode())])
        a = self.wait()
        self.assertIn("local-only",self.lab.ai.calls[-1][0])
        for i in (0,1):
            d = dict(topic=self.a,mid=a["messages"][i]["id"])
            val = self.req("suggest",**d)
            self.assertEqual(len(self.req("book")["topics"]),4+i)
            new = self.req("add", **d, **val)["topics"][-1]
            self.assertFalse(new["messages"])
            self.assertEqual(new["parent"]["role"],a["messages"][i]["role"])
        self.send(new["id"],"派生")
        self.wait(-1)
        self.assertNotIn("local-only",self.lab.ai.calls[-1][0])

    def test_02_13_optional_material_cover_not_sent(self):
        from test_storage import pdf, picture
        self.req("saveBook", memo="改訂", source="本文の合言葉", cover=picture("JPEG"),
                 files=[picture("PNG"),pdf(),pdf(blank=True)])
        self.send(self.a,"メモから")
        self.wait()
        prompt, params = self.lab.ai.calls[-1]
        self.assertFalse(params["images"])
        self.assertNotIn("本文の合言葉",prompt)
        self.assertNotIn("Cloud-72",prompt)
        self.send(self.a,"添付を確認",material=True)
        self.assertIn("OCR",self.wait()["messages"][-1]["text"])
        prompt, params = self.lab.ai.calls[-1]
        self.assertEqual([p.suffix for p in params["images"]],[".png"])
        self.assertIn("Cloud-72",prompt)
        self.assertIn("本文の合言葉",prompt)
        self.req("saveBook", memo="再改訂", source="", keep=[])
        self.send(self.a,"資料を再確認",material=True)
        self.wait()
        prompt, params = self.lab.ai.calls[-1]
        self.assertNotIn("Cloud-72",prompt)
        self.assertFalse(params["images"])
        self.assertIn("再改訂",prompt)

    def test_manual_when_unverified(self):
        self.lab.ai.models = []
        with self.assertRaises(ValueError):
            self.req("generate")
        t = self.req("add",title="自分の問い")["topics"][-1]
        self.assertTrue(t["manual"])
        self.assertIsNone(t["score"])
        with self.assertRaises(ValueError):
            self.send(t["id"],"まだ送信不可")
        self.assertFalse(self.wait(-1)["messages"])

    def test_16_overlap(self):
        self.req("update",topic=self.a,model="検証用B",effort="high")
        self.send(self.a,"停止テスト")
        with self.assertRaises(ValueError):
            self.send(self.a,"重複")
        self.send(self.b,"B")
        self.assertEqual(self.wait(1)["messages"][-1]["status"],"done")
        self.req("stop",topic=self.a)
        a = self.wait()
        self.assertEqual(a["messages"][-1]["status"],"stopped")
        self.assertEqual(a["messages"][-1]["text"],"途中")
        self.send(self.a,"続き")
        self.wait()
        call = self.lab.ai.calls[-1][1]
        self.assertEqual((call["model"],call["effort"],call["session"]), ("検証用B","high",a["session"]))

    def test_http(self):
        with create_server(self.lab,0) as srv:
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            try:
                url = "http://127.0.0.1:%s" % srv.server_port
                fetch = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
                self.assertIn(b"DeepYomi",fetch(url).read())
                headers = {"Content-Type":"application/json","X-ReadingLab":"1"}
                req = urllib.request.Request(url+"/api/status",b"{}",headers)
                status = json.load(fetch(req))
                self.assertEqual(status["books"][0]["id"],self.bid)
                self.assertTrue(status["supportsNotesDownload"])
                oversize = json.dumps(dict(text="x"*1_000_001, previous="")).encode()
                with self.assertRaises(HTTPError) as err:
                    fetch(urllib.request.Request(url+"/api/saveChatInstructions", oversize, headers))
                failure = json.load(err.exception)["failure"]
                self.assertEqual(failure["recovery"], "reduce_input")
                self.assertEqual(failure["limit"], 1_000_000)
                for browser in ({"Origin": url}, {"Sec-Fetch-Site": "same-origin"}):
                    change = dict(text="stale tab", previous="")
                    request = urllib.request.Request(url+"/api/saveChatInstructions",
                                                     json.dumps(change).encode(), {**headers, **browser})
                    with self.assertRaises(HTTPError) as stale:
                        fetch(request)
                    self.assertIn("再読み込み", json.load(stale.exception)["error"])
                    self.assertEqual(self.lab.store.chat_instructions(), "")
                current = dict(id=self.bid, expectedLibrary=status["libraryView"])
                req = urllib.request.Request(url+"/api/book", json.dumps(current).encode(), {**headers, "Origin":url})
                self.assertEqual(json.load(fetch(req))["id"], self.bid)
                self.req("save", revision=self.req("book")["revision"], output="考察のみ\n")
                req = urllib.request.Request(url+"/api/downloadNotes",json.dumps({"id":self.bid}).encode(),headers)
                self.assertEqual(json.load(fetch(req)),dict(title="空の観察",output="考察のみ\n"))
                for hdr in ({"Origin":"https://example.org"},{"Host":"example.org"},{"X-ReadingLab":"0"}):
                    with self.assertRaises(HTTPError) as e:
                        fetch(urllib.request.Request(url+"/api/status",b"{}", {**headers,**hdr}))
                    self.assertEqual(e.exception.code,403)
                with self.assertRaises(HTTPError):
                    fetch(url+"/storage.py")
            finally:
                srv.shutdown()
