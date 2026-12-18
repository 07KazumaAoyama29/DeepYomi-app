"""Exercise real dispatch, storage and Responses serialization without cloud access."""
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from providers import Providers
from reading import ReadingLab, make_message
from storage import Store
from test_reading import Fake
from test_responses_ai import completed, events
from test_claude_ai import answer as claude_answer


class ProviderTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.oauth = Mock()
        self.oauth.status.return_value = dict(connected=False, pending=False)
        self.oauth.token.return_value = "dummy-plan-token"
        transport = patch("vendor_http.HTTPSConnection")
        self.https = transport.start()
        self.conn = self.https.return_value
        self.addCleanup(transport.stop)
        self.codex = Mock(side_effect=Fake)
        self.manager = Providers(self.home, codex=self.codex, oauth=self.oauth)
        self.lab = ReadingLab(Store(self.home / "location.json"), self.manager)
        self.lab.dispatch("configure", dict(path=str(self.home)))
        self.bid = self.lab.dispatch("saveBook", dict(title="架空の庭", memo="いつ咲く？"))["id"]
        self.tid = self.req("add", title="花はいつ咲く？")["topics"][0]["id"]

    def reply(self, value, status=200):
        stream = BytesIO(value if isinstance(value, bytes) else json.dumps(value).encode())
        stream.status = status
        self.conn.getresponse.return_value = stream

    def req(self, action, **values):
        values.setdefault("expectedProvider", self.lab.provider)
        return self.lab.dispatch(action, dict(id=self.bid, **values))

    def change(self, mode, action="select", **values):
        return self.lab.dispatch("provider", dict(provider=mode, action=action,
                                                  expectedProvider=self.lab.provider, **values))

    def connect(self):
        self.change("api")
        self.reply(dict(data=[dict(id="gpt-4.1-mini")]))
        return self.change("api", "connect", key="dummy-personal-key")

    def send(self, text, style="standard"):
        self.req("send", revision=self.req("book")["revision"], topic=self.tid, text=text, style=style)
        for _ in range(200):
            topic = self.req("book")["topics"][0]
            if not topic["busy"]:
                self.assertEqual(topic["messages"][-1]["status"], "done")
                return topic
            time.sleep(.01)
        self.fail("timeout")

    def test_first_run_is_offline_chatgpt_and_preserves_selected_cli(self):
        state = self.lab.status()
        self.assertEqual(state["provider"], "chatgpt")
        self.assertFalse(state["ai"])
        self.assertFalse(state["connection"]["connected"])
        self.codex.assert_not_called()
        self.oauth.start.assert_not_called()
        self.oauth.token.assert_not_called()
        self.https.assert_not_called()
        self.assertFalse((self.home / "provider.json").exists())
        self.change("codex")
        reopened = Providers(self.home, codex=Fake, oauth=self.oauth)
        self.assertEqual(reopened.mode, "codex")
        self.assertTrue(reopened.models)

    def test_plan_scoring_and_completion_review_require_opt_in(self):
        self.oauth.status.return_value = dict(connected=True, pending=False)
        self.reply(dict(models=[dict(visibility="list",slug="gpt-4.1-mini")]))
        self.change("chatgpt", "refresh")
        model = "gpt-4.1-mini"
        self.req("update", topic=self.tid, model=model, effort="auto")
        self.reply(events(completed("春です")))
        self.send("いつ？")
        self.req("update", topic=self.tid, state="完了")
        self.conn.request.reset_mock()
        self.req("add", title="ほかの季節は？")
        self.req("reviewRelated", topic=self.tid)
        self.conn.request.assert_not_called()
        self.reply(events(completed('{"score":4}')))
        added = self.req("add", title="夏なら？", scoreWithAI=True)
        self.assertEqual(added["topics"][-1]["score"], 4)
        self.req("setGeneration", scope="review", review=True, reviewModel=model, reviewEffort="auto")
        self.reply(events(completed('{"matches":[]}')))
        self.req("reviewRelated", topic=self.tid)
        self.assertEqual(self.conn.request.call_count, 2)

    def test_switch_and_resume(self):
        self.req("saveChatInstructions", text="引用と解釈を区別", previous="")
        self.change("codex")
        self.req("update", topic=self.tid, model="検証用A", effort="low")
        first = self.send("最初の質問")
        self.assertTrue(first["session"])
        self.connect()
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        self.reply(events(completed("春です")))
        current = self.send("次の質問")
        self.assertIsNone(current["session"])
        _, _, body, headers = self.conn.request.call_args.args
        self.assertEqual(headers["Authorization"], "Bearer dummy-personal-key")
        payload = body.decode()
        self.assertNotIn(first["session"], payload)
        self.assertIn("最初の質問", payload)
        self.assertIn("引用と解釈を区別", payload)
        self.assertEqual(current["messages"][-1]["provider"], "api")
        self.change("chatgpt")
        self.change("chatgpt", "login", profile="")
        self.oauth.start.assert_called_once_with("")
        self.oauth.status.return_value = dict(connected=True, pending=False)
        self.reply(dict(models=[dict(visibility="list",slug="gpt-4.1-mini")]))
        self.change("chatgpt", "refresh")
        self.reply(events(completed("桜です")))
        self.send("どんな花？")
        _, _, body, headers = self.conn.request.call_args.args
        self.assertEqual(headers["Authorization"], "Bearer dummy-plan-token")
        self.assertIn("春です", body.decode())
        self.assertIn("引用と解釈を区別", body.decode())
        self.change("chatgpt", "logout")
        self.oauth.logout.assert_called_once()
        self.change("codex")
        self.req("update", topic=self.tid, model="検証用A", effort="low")
        last = self.send("続けて")
        self.assertNotEqual(last["session"], first["session"])
        self.assertIn("桜です", self.manager._clients["codex"].calls[-1][0])
        self.assertIn("引用と解釈を区別", self.manager._clients["codex"].calls[-1][0])

    def test_separate_settings_and_no_key_on_disk(self):
        state = self.connect()
        self.assertTrue(state["ai"])
        self.assertNotIn("dummy-personal-key", str(state))
        self.req("setGeneration", scope="generation", model="gpt-4.1-mini", effort="auto")
        self.assertNotIn("model", self.change("codex")["generation"])
        self.assertEqual(self.change("api")["generation"]["model"], "gpt-4.1-mini")
        reopened = Providers(self.home, codex=Fake)
        self.assertEqual(reopened.mode, "api")
        self.assertFalse(reopened.connection()["connected"])
        self.assertEqual(reopened.models, [])
        for file in self.home.rglob("*"):
            if file.is_file():
                self.assertNotIn(b"dummy-personal-key", file.read_bytes())
        self.assertFalse(self.change("api", "logout")["ai"])

    def test_bad_key_and_stale_tab(self):
        self.change("api")
        self.reply(b"dummy-personal-key", 401)
        with self.assertRaisesRegex(ValueError, "API キー"):
            self.change("api","connect",key="dummy-personal-key")
        self.assertFalse(self.manager.connection()["connected"])
        with self.assertRaisesRegex(ValueError,"別の画面"):
            self.req("add",title="古いタブ",expectedProvider="codex")
        with self.assertRaisesRegex(ValueError,"別の画面"):
            self.lab.dispatch("add",dict(id=self.bid,title="旧バージョン"))
        with self.assertRaisesRegex(ValueError,"Codex CLI"):
            self.req("verifyChat")
        self.assertEqual(self.conn.request.call_count,1)
        self.assertEqual(self.lab.provider,"api")
        self.assertFalse(self.lab.status()["ai"])

    def test_pending_and_busy(self):
        self.change("chatgpt")
        self.oauth.status.return_value = dict(connected=False,pending=True)
        with self.assertRaisesRegex(ValueError, "ログイン"):
            self.change("api")
        self.change("chatgpt", "cancel")
        self.oauth.cancel.assert_called_once()
        self.oauth.logout.assert_not_called()
        self.oauth.status.return_value = dict(connected=False,pending=False)
        self.lab.pending = 1
        with self.assertRaisesRegex(ValueError, "AI 処理中"):
            self.change("api")
        self.lab.pending = 0
        self.lab.jobs[("id","topic")] = Mock()
        with self.assertRaisesRegex(ValueError, "AI 処理中"):
            self.change("api")

    def test_retired_provider_requires_explicit_selection(self):
        self.change("codex")
        self.req("update", topic=self.tid, model="検証用A", effort="low")
        self.send("保存済みの質問")
        (self.home / "provider.json").write_text('{"provider":"gemini"}', encoding="utf8")
        factory = Mock(return_value=Fake())
        self.manager = Providers(self.home, codex=factory, oauth=self.oauth)
        self.lab = ReadingLab(Store(self.home / "location.json"), self.manager)
        status = self.lab.status()
        self.assertFalse(status["ai"])
        self.assertFalse(status["connection"]["connected"])
        self.assertIn("接続先を選択",status["connection"]["error"])
        self.assertEqual(self.req("book")["topics"][0]["messages"][0]["text"], "保存済みの質問")
        with self.assertRaisesRegex(ValueError,"接続先を選択"):
            self.change("gemini")
        factory.assert_not_called()
        self.https.assert_not_called()
        self.assertTrue(self.change("codex")["ai"])

    def test_vendor_isolation_and_history(self):
        self.req("saveChatInstructions", text="参考例を添える", previous="")
        self.connect()
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        self.req("setGeneration", scope="generation", model="gpt-4.1-mini", effort="auto")
        self.reply(events(completed("花は春に咲きます。")))
        self.send("開花の季節は？")
        self.https.assert_called_with("api.openai.com",timeout=15)
        headers = self.conn.request.call_args.args[3]
        self.assertEqual(headers["Authorization"],"Bearer dummy-personal-key")
        self.assertNotIn("x-api-key",headers)
        self.req("saveReflection", revision=0, workRating=3, experienceRating=4, impression="感想")
        self.assertNotIn("model",self.change("claude")["generation"])
        self.reply(dict(data=[dict(id="claude-no-search",capabilities={})]))
        self.change("claude","connect",key="sk-ant-dummy")
        with self.assertRaisesRegex(ValueError,"検索"):
            self.req("analyzeReflection",revision=1,web=True)
        self.reply(dict(data=[dict(id="claude-demo",capabilities=dict(
            server_tools=dict(web_search=dict(supported=True))))]))
        self.change("claude","refresh")
        self.req("update",topic=self.tid,model="claude-demo",effort="auto")
        self.conn.getresponse.return_value = claude_answer("日照にもよります。")
        topic = self.send("条件は？")
        self.https.assert_called_with("api.anthropic.com",timeout=15)
        _, path, body, headers = self.conn.request.call_args.args
        self.assertEqual(path,"/v1/messages")
        self.assertEqual(headers["x-api-key"],"sk-ant-dummy")
        self.assertNotIn("Authorization",headers)
        self.assertNotIn("tools",json.loads(body))
        self.assertIn("花は春に咲きます",body.decode())
        self.assertIn("参考例を添える",body.decode())
        self.assertEqual([m["provider"] for m in topic["messages"] if m["role"]=="assistant"],
                         ["api","claude"])
        self.conn.getresponse.return_value = claude_answer("未確認です。")
        self.send("文献は？","verify")
        self.assertEqual(json.loads(self.conn.request.call_args.args[2])["tools"][0]["name"],"web_search")
        self.conn.getresponse.return_value = claude_answer('{"analysis":"再考"}')
        result = self.req("analyzeReflection",revision=1)
        self.assertEqual(result["reflection"]["analysis"],"再考")
        self.assertNotIn("参考例を添える",self.conn.request.call_args.args[2].decode())
        self.change("claude","logout")
        self.assertEqual(self.change("api")["generation"]["model"],"gpt-4.1-mini")
        self.reply(dict(data=[dict(id="gpt-4.1-mini")]))
        self.assertTrue(self.change("api","refresh")["ai"])
        self.assertEqual(self.conn.request.call_args.kwargs["headers"],{"Authorization":"Bearer dummy-personal-key"})
        self.assertFalse(self.change("claude")["ai"])
        for path in self.home.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"sk-ant-dummy",path.read_bytes())
                self.assertNotIn(b"dummy-personal-key",path.read_bytes())

    def test_wrong_vendor_key_never_leaves_app(self):
        for mode,key in [("api","sk-ant-example"), ("claude","sk-proj-example"),
                         ("claude","AIza-example"), ("claude","AQ.example")]:
            self.change(mode)
            with self.assertRaisesRegex(ValueError,"別の接続先"):
                self.change(mode,"connect",key=key)
        self.https.assert_not_called()

    def test_long_history_preserved_locally(self):
        self.connect()
        book = self.req("book")
        topic = book["topics"][0]
        topic.update(model="gpt-4.1-mini",effort="auto")
        for i in range(52):
            for role, text in [("user",f"第{i}問"), ("assistant","答"*2000)]:
                topic["messages"].append(make_message(role,text))
        self.lab.store.save_topics(self.bid,book["topics"])
        self.reply(events(completed("続き")))
        final = self.send("追加の質問")
        prompt = json.loads(self.conn.request.call_args.args[2])["input"][0]["content"][0]["text"]
        self.assertLessEqual(len(prompt),100000)
        self.assertNotIn("第0問",prompt)
        self.assertIn("第51問",prompt)
        self.assertIn("件を参照",final["messages"][-1]["text"])
        self.assertEqual(final["messages"][0]["text"],"第0問")
        self.assertEqual(len(final["messages"]),106)
