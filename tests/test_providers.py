"""Exercise real dispatch, storage and Responses serialization without cloud access."""
from io import BytesIO
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import codex_bridge
from ai_errors import AIError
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

    def send(self, text, style="standard", *, expected="done", **options):
        self.req("send", revision=self.req("book")["revision"], topic=self.tid, text=text, style=style, **options)
        for _ in range(200):
            topic = next(t for t in self.req("book")["topics"] if t["id"] == self.tid)
            if not topic["busy"]:
                self.assertEqual(topic["messages"][-1]["status"], expected)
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

    def test_rejected_oauth_blocks_until_successful_login(self):
        self.oauth.status.return_value = dict(connected=True, pending=False, account="demo", profile="demo-profile")
        self.oauth.login_count = 1
        catalog = dict(models=[dict(visibility="list", slug="gpt-5.4")])
        self.reply(catalog)
        self.change("chatgpt", "refresh")
        self.req("update", topic=self.tid, model="gpt-5.4", effort="low")
        self.reply(b"private-response", 401)
        self.conn.request.reset_mock()
        failed = self.send("続き", expected="failed")["messages"][-1]
        state = self.lab.status()
        self.assertFalse(state["ai"])
        self.assertFalse(state["connection"]["connected"])
        self.assertEqual(state["connection"]["failure"], failed["failure"])
        self.assertEqual(failed["failure"]["recovery"], "login")
        self.assertNotIn("private-response", str(failed))
        self.change("chatgpt", "login")
        self.change("chatgpt", "cancel")
        with self.assertRaisesRegex(AIError, "再ログイン"):
            self.send("", retry=True)
        self.conn.request.assert_called_once()
        self.oauth.logout.assert_not_called()
        self.oauth.login_count += 1
        self.assertTrue(self.lab.status()["connection"]["connected"])
        self.reply(catalog)
        self.change("chatgpt", "refresh")
        self.reply(events(completed("復帰")))
        topic = self.send("", retry=True)
        self.assertEqual(len(topic["messages"]), 2)
        self.assertEqual(topic["messages"][0]["failedAttempts"][0]["failure"], failed["failure"])

    def test_retry_stops_on_different_chatgpt_profile_even_when_confirmed(self):
        self.oauth.status.return_value = dict(connected=True, pending=False, profile="private-profile")
        catalog = dict(models=[dict(visibility="list", slug="gpt-5.4")])
        self.reply(catalog)
        self.change("chatgpt", "refresh")
        self.req("update", topic=self.tid, model="gpt-5.4", effort="low")
        self.reply({}, 503)
        failed = self.send("一度だけ", expected="failed")["messages"][-1]
        self.oauth.status.return_value["profile"] = "second-private-profile"
        self.reply(catalog)
        state = self.change("chatgpt", "refresh")
        self.conn.request.reset_mock()
        with self.assertRaisesRegex(ValueError,"前回と異なる"):
            self.send("", retry=True, retryMessage=failed["id"], retryView=state["compactionView"], confirmRetry=True)
        self.conn.request.assert_not_called()
        self.assertNotIn("private-profile", str(self.req("book")))

    def test_retry_after_key_change_or_restart_needs_current_confirmation(self):
        self.connect()
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        self.reply({}, 503)
        failed = self.send("質問", expected="failed")["messages"][-1]
        def replace_key(key):
            self.reply(dict(data=[dict(id="gpt-4.1-mini")]))
            view = self.change("api", "connect", key=key)["compactionView"]
            self.conn.request.reset_mock()
            return view
        old = replace_key("another-test-key")
        with self.assertRaises(AIError) as err:
            self.send("", retry=True, retryMessage=failed["id"], retryView=old)
        self.assertEqual(err.exception.code, "verify_retry")
        self.conn.request.assert_not_called()
        self.lab = ReadingLab(Store(self.home / "location.json"), Providers(self.home))
        current = replace_key("another-test-key")
        with self.assertRaisesRegex(ValueError,"接続情報"):
            self.send("", retry=True, retryMessage=failed["id"], retryView=old, confirmRetry=True)
        with self.assertRaises(AIError) as err:
            self.send("", retry=True, retryMessage=failed["id"], retryView=current)
        self.assertEqual(err.exception.code, "verify_retry")
        self.conn.request.assert_not_called()
        self.assertEqual(self.req("book")["topics"][0]["messages"][-1], failed)
        self.reply(events(completed("確認後")))
        final = self.send("", retry=True, retryMessage=failed["id"], retryView=current, confirmRetry=True)
        self.conn.request.assert_called_once()
        self.assertEqual(len(final["messages"]), 2)
        self.assertNotIn("another-test-key", str(final))

    def test_invalid_key_blocks_only_its_own_provider(self):
        self.connect()
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        self.reply({}, 401)
        failed = self.send("一回だけ", expected="failed")["messages"][-1]
        self.assertEqual(failed["failure"]["code"], "invalid_key")
        self.assertFalse(self.manager.connection()["connected"])
        self.assertTrue(self.change("codex")["ai"])
        self.req("update", topic=self.tid, model="検証用A", effort="low")
        with self.assertRaisesRegex(ValueError, "前回の接続先"):
            self.send("", retry=True, retryMessage=failed["id"])
        self.assertFalse(self.manager._clients["codex"].calls)
        self.assertEqual(self.req("book")["topics"][0]["messages"][-1], failed)
        self.assertFalse(self.change("api")["ai"])
        self.assertTrue(self.connect()["ai"])
        self.assertNotIn("failure", self.manager.connection())

    def test_http_failures_do_not_clear_credentials_or_repeat_requests(self):
        self.connect()
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        for status, code, category in [
            (400, "context_length_exceeded", "input_too_long"),
            (400, "unknown", "request"), (404, "model_not_found", "model_unavailable"),
            (403, "", "permission"), (413, "", "input_too_long"),
            (429, "", "rate_limit"), (503, "", "service"),
        ]:
            with self.subTest(status=status, code=code):
                self.conn.request.reset_mock()
                self.reply(dict(error=dict(code=code, message="private-response")), status)
                failed = self.send("失敗", expected="failed")["messages"][-1]
                self.assertEqual(failed["failure"]["code"], category)
                self.assertNotIn("private-response", str(failed))
                self.conn.request.assert_called_once()
                self.assertTrue(self.lab.status()["ai"])
        self.reply({}, 503)
        with self.assertRaises(AIError):
            self.change("api", "refresh")
        self.assertTrue(self.lab.status()["ai"])
        self.reply({}, 401)
        with self.assertRaises(AIError):
            self.change("api", "refresh")
        self.assertFalse(self.lab.status()["ai"])

    def test_interrupted_stream_keeps_partial_answer_and_flags_uncertainty(self):
        self.connect()
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        self.conn.request.reset_mock()
        self.conn.connect.side_effect = TimeoutError("private-exception")
        early = self.send("接続前", expected="failed")["messages"][-1]
        self.assertFalse(early["failure"]["uncertain"])
        self.assertNotIn("private-exception", str(early))
        self.conn.request.assert_not_called()
        self.conn.connect.side_effect = None
        self.reply(events(dict(type="response.output_text.delta", delta="受信済み")))
        late = self.send("", retry=True, expected="failed")["messages"][-1]
        self.assertEqual(late["text"], "受信済み")
        self.assertEqual(late["failure"], dict(code="network", recovery="check_connection", uncertain=True))
        self.assertIn("重複", late["error"])
        self.conn.request.assert_called_once()
        self.assertTrue(self.lab.status()["ai"])

    def test_repeated_http_failures_and_manual_recovery_across_vendors(self):
        self.oauth.status.return_value = dict(connected=True, pending=False, profile="mock-profile")
        for mode in ("chatgpt", "api", "claude"):
            self.change(mode)
            model = "claude-demo" if mode == "claude" else "gpt-4.1-mini"
            if mode == "chatgpt":
                self.reply(dict(models=[dict(visibility="list", slug=model)]))
                self.change(mode, "refresh")
            else:
                self.reply(dict(data=[dict(id=model)]))
                self.change(mode, "connect", key="dummy-key")
            self.req("update", topic=self.tid, model=model, effort="auto")
            self.conn.request.reset_mock()
            for i, (status, code) in enumerate([(403, "permission"), (429, "rate_limit"),
                                                (500, "service"), (504, "service"), (None, "network")]):
                with self.subTest(mode=mode, status=status):
                    question = f"問い[{mode}-{i}]"
                    if status:
                        self.reply(b"private-error", status)
                    else:
                        self.conn.getresponse.side_effect = TimeoutError("private-error")
                    failed = self.send(question, expected="failed")["messages"][-1]
                    self.conn.getresponse.side_effect = None
                    self.assertEqual(failed["failure"]["code"], code)
                    self.assertEqual(failed["failure"]["uncertain"], status in (504, None))
                    self.assertNotIn("private-error", str(failed))
                    self.assertTrue(self.lab.status()["ai"])
                    self.assertEqual(self.conn.request.call_count, 2*i+1)
                    if mode == "claude":
                        self.conn.getresponse.return_value = claude_answer("復帰")
                    else:
                        self.reply(events(completed("復帰")))
                    topic = self.send("", retry=True, retryMessage=failed["id"])
                    self.assertEqual(self.conn.request.call_count, 2*i+2)
                    body = self.conn.request.call_args.args[2].decode()
                    self.assertEqual(body.count(question), 1)
                    self.assertNotIn("context_management", body)
                    self.assertEqual(topic["messages"][-2]["failedAttempts"], [failed])
                    self.assertEqual(topic["messages"][-1]["provider"], mode)
        self.assertEqual(len(self.req("book")["topics"][0]["messages"]), 30)
        self.codex.assert_not_called()

    def test_review_selected_snapshot_and_refusal_stop_across_all_connections(self):
        from test_send_review import SOURCE, URL
        self.oauth.status.return_value = dict(connected=True, pending=False, profile="mock-profile")
        cli = Fake()
        cli.ask = Mock(side_effect=AIError("policy_blocked","模擬拒否"))
        self.codex.side_effect = None
        self.codex.return_value = cli
        self.req("saveBook",memo="雲",urls=URL,urlSources=[SOURCE])
        for mode in ("chatgpt", "api", "claude", "codex"):
            with self.subTest(mode=mode):
                self.change(mode)
                model = "claude-demo" if mode == "claude" else "gpt-4.1-mini"
                if mode == "chatgpt":
                    self.reply(dict(models=[dict(visibility="list", slug=model)]))
                    self.change(mode, "refresh")
                elif mode == "codex":
                    model = Fake.models[0]["id"]
                else:
                    self.reply(dict(data=[dict(id=model)]))
                    self.change(mode, "connect", key="dummy-key")
                self.req("update", topic=self.tid, model=model, effort="low" if mode=="codex" else "auto")
                self.conn.request.reset_mock()
                self.reply(dict(error=dict(code="content_policy_violation")),400)
                text = "問い-" + mode
                review = self.req("send", topic=self.tid, revision=self.req("book")["revision"],
                                  text=text, sourceUrls=[URL])["reviewRequired"]
                self.conn.request.assert_not_called()
                cli.ask.assert_not_called()
                chat = self.send(text, expected="failed",sourceUrls=[URL],reviewToken=review["token"])
                self.assertEqual(chat["messages"][-1]["failure"]["code"],"policy_blocked")
                with self.assertRaises(AIError):
                    self.send("",retry=True)
                if mode == "codex":
                    cli.ask.assert_called_once()
                    body = cli.ask.call_args.args[0]
                else:
                    self.conn.request.assert_called_once()
                    body = self.conn.request.call_args.args[2].decode()
                self.assertIn("未引用の文", body)
                self.assertNotIn("private-redirect",body)
                self.assertEqual(body.count("問い-"),1)

    def test_parallel_stream_failure_is_isolated_from_other_answer_and_notes(self):
        self.connect()
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        book = self.req("add", title="水やりの時期は？")
        other = book["topics"][1]["id"]
        arrived, resume = threading.Event(), threading.Event()

        class PausedStream(BytesIO):
            status = 200

            def __iter__(self):
                yield from self.readlines()
                arrived.set()
                if not resume.wait(5):
                    raise AssertionError("first stream was never released")
                raise ConnectionResetError()

        first = PausedStream(events(dict(type="response.output_text.delta", delta="未完の断片")))
        self.conn.getresponse.return_value = first
        self.conn.request.reset_mock()
        self.req("send", topic=other, text="苗の問い", revision=book["revision"])
        try:
            self.assertTrue(arrived.wait(5))
            self.reply(events(completed("開花の答え")))
            self.send("開花の問い")
            self.assertNotIn("未完の断片", self.conn.request.call_args.args[2].decode())
            self.req("save", revision=book["revision"], output="並行編集中の考察")
            with self.assertRaisesRegex(ValueError, "AI 処理中"):
                self.change("claude")
        finally:
            resume.set()
        for _ in range(300):
            book = self.req("book")
            if not book["topics"][1]["busy"]:
                break
            time.sleep(.01)
        a, b = book["topics"]
        self.assertEqual(a["messages"][-1]["text"], "開花の答え")
        failed = b["messages"][-1]
        self.assertEqual((failed["status"], failed["text"]), ("failed", "未完の断片"))
        self.assertTrue(failed["failure"]["uncertain"])
        self.assertEqual(self.conn.request.call_count, 2)
        self.tid = other
        self.reply(events(completed("苗の答え")))
        self.send("", retry=True, retryMessage=failed["id"])
        prompt = self.conn.request.call_args.args[2].decode()
        self.assertIn("並行編集中の考察", prompt)
        self.assertEqual(prompt.count("苗の問い"), 1)
        self.assertNotIn("開花の答え", prompt)
        self.assertNotIn("未完の断片", prompt)
        self.assertEqual(self.conn.request.call_count, 3)
        saved = self.lab.store.get(self.bid)
        self.assertEqual(saved["topics"][0], a)
        self.assertEqual(saved["topics"][1]["messages"][-1]["text"], "苗の答え")
        self.assertEqual(saved["output"], "並行編集中の考察")
        self.assertFalse(self.lab.jobs or self.lab.live or self.lab.unsaved_replies or self.lab.retry_owners)

    def test_missing_cli_thread_needs_confirmation_then_replays_once(self):
        # Keep Codex.ask and Client.call, replace the CLI process and local settings.
        self.enterContext(patch.object(codex_bridge, "STAMP", self.home / "check.json"))
        self.enterContext(patch.object(codex_bridge, "fingerprint", return_value="test"))
        self.enterContext(patch.object(codex_bridge, "instructions", return_value="読書用"))
        cli = codex_bridge.Codex()
        cli.verified, cli.models = "test", Fake.models
        self.codex.side_effect = None
        self.codex.return_value = cli
        client = codex_bridge.Client.__new__(codex_bridge.Client)
        client.seq, client.pending = 0, []
        client.initialize, client.close, client.write = Mock(return_value=Fake.models), Mock(), Mock()
        client.stream = Mock(side_effect=[("最初の答え", False), ("次の答え", False)])
        self.enterContext(patch.object(codex_bridge, "Client", return_value=client))

        def started(sid):
            return dict(thread=dict(id=sid, environments=[]), model="検証用A", reasoningEffort="low",
                        sandbox=dict(type="readOnly", networkAccess=False),
                        approvalPolicy="never", modelProvider="openai")

        client.read = Mock(side_effect=[
            dict(id=1, result=started("A")), dict(id=2, result=dict(data=[])),
            dict(id=3, result=dict(turn=dict(id="first"))),
            dict(id=4, error=dict(message="thread not found: A")),
            dict(id=5, result=started("B")), dict(id=6, result=dict(data=[])),
            dict(id=7, result=dict(turn=dict(id="second"))),
        ])
        view = self.change("codex")["compactionView"]
        self.req("update", topic=self.tid, model="検証用A", effort="low")
        self.assertEqual(self.send("最初の問い")["session"], "A")
        failed = self.send("次の問い", expected="failed")["messages"][-1]
        self.assertEqual(failed["failure"]["code"], "session_missing")
        self.assertEqual(client.write.call_args.args[0]["method"], "thread/resume")
        retry = dict(retry=True, fresh=True, retryView=view, retryMessage=failed["id"])
        with self.assertRaises(AIError) as err:
            self.send("", **retry)
        self.assertEqual(err.exception.code, "verify_retry")
        self.assertEqual(client.write.call_count, 4)
        topic = self.send("", confirmRetry=True, **retry)
        self.assertEqual(topic["session"], "B")
        self.assertEqual(len(topic["messages"]), 4)
        calls = [c.args[0] for c in client.write.call_args_list]
        self.assertEqual(calls[4]["method"], "thread/start")
        turns = [c["params"] for c in calls if c["method"] == "turn/start"]
        self.assertEqual([t["threadId"] for t in turns], ["A", "B"])
        prompt = turns[-1]["input"][0]["text"]
        for text in ("最初の問い", "最初の答え", "次の問い"):
            self.assertEqual(prompt.count(text), 1)
        self.https.assert_not_called()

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

    def compact_turn(self, text, answer, **options):
        response = completed(answer)
        response["response"]["output"][0]["role"] = "assistant"
        response["response"]["output"].insert(0, dict(type="compaction", encrypted_content="opaque-test-"+text))
        self.reply(events(response))
        return self.send(text, compact=True, compactionView=self.lab.status()["compactionView"], **options)

    def test_plan_compaction_replay_keeps_raw_log_local(self):
        self.oauth.status.return_value = dict(connected=True, pending=False)
        self.reply(dict(models=[dict(visibility="list", slug="gpt-5.4")]))
        view = self.change("chatgpt", "refresh")["compactionView"]
        self.req("update", topic=self.tid, model="gpt-5.4", effort="low")
        first = self.compact_turn("一番古い問い", "回答その一")
        self.assertTrue(first["messages"][-1]["compacted"])
        self.reply(events(completed("回答その二")))
        self.send("二番目の問い", compact=True, compactionView=view)
        self.reply(events(completed("回答その三")))
        topic = self.send("三番目の問い", compact=True, compactionView=view)
        body = json.loads(self.conn.request.call_args.args[2])
        self.assertEqual(body["input"][0]["encrypted_content"], "opaque-test-一番古い問い")
        self.assertEqual(body["input"][1]["role"], "assistant")
        prompt = body["input"][-1]["content"][0]["text"]
        self.assertNotIn("一番古い問い", prompt)
        self.assertIn("二番目の問い", prompt)
        self.assertIn("回答その二", prompt)
        self.assertTrue(topic["messages"][-1]["usedCompaction"])
        self.assertEqual(topic["messages"][0]["text"], "一番古い問い")
        self.assertNotIn("opaque-test-", json.dumps(self.req("book")))
        for file in self.home.rglob("*.json"):
            self.assertNotIn(b"opaque-test-", file.read_bytes())
        self.reply(events(completed("原文から続行")))
        self.send("圧縮なし")
        body = json.loads(self.conn.request.call_args.args[2])
        self.assertNotIn("context_management", body)
        self.assertEqual(len(body["input"]), 1)
        self.assertIn("一番古い問い", body["input"][0]["content"][0]["text"])
        self.assertFalse(self.lab.compaction.entries)

    def test_replay_reset_for_material_settings_provider_and_library(self):
        view = self.connect()["compactionView"]
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        self.compact_turn("先の質問", "先の回答", material=True)
        self.compact_turn("本文を外す", "回答")
        self.assertEqual(len(json.loads(self.conn.request.call_args.args[2])["input"]), 1)
        self.req("saveChatInstructions", previous="", text="簡潔に")
        self.compact_turn("指示を変更", "回答")
        self.assertEqual(len(json.loads(self.conn.request.call_args.args[2])["input"]), 1)
        self.assertTrue(self.lab.compaction.entries)
        self.change("api", "logout")
        self.assertFalse(self.lab.compaction.entries)
        self.connect()
        with self.assertRaisesRegex(ValueError, "選び直し"):
            self.send("古い画面", compact=True, compactionView=view)
        self.compact_turn("接続後", "回答")
        self.assertEqual(len(json.loads(self.conn.request.call_args.args[2])["input"]), 1)
        self.lab.dispatch("configure", dict(path=str(self.home)))
        self.assertFalse(self.lab.compaction.entries)

    def test_unsupported_compaction_only_retries_after_explicit_send(self):
        view = self.connect()["compactionView"]
        self.req("update", topic=self.tid, model="gpt-4.1-mini", effort="auto")
        self.conn.request.reset_mock()
        self.reply({}, status=400)
        failed = self.send("長い議論", expected="failed", compact=True, compactionView=view)
        self.assertTrue(failed["messages"][-1]["compactAttempt"])
        self.conn.request.assert_called_once()
        self.reply(events(completed("続き")))
        topic = self.send("", retry=True)
        self.assertEqual(len(topic["messages"]), 2)
        self.assertNotIn("context_management", json.loads(self.conn.request.call_args.args[2]))
        self.assertEqual(self.conn.request.call_count, 2)

    def test_long_history_preserved_locally(self):
        self.connect()
        book = self.req("book")
        topic = book["topics"][0]
        topic.update(model="gpt-4.1-mini",effort="auto")
        for i in range(52):
            for role, text in [("user",f"第{i}問"), ("assistant","答"*20_000)]:
                topic["messages"].append(make_message(role,text))
        self.lab.store.save_topics(self.bid,book["topics"])
        self.reply(events(completed("続き")))
        final = self.send("追加の質問")
        prompt = json.loads(self.conn.request.call_args.args[2])["input"][0]["content"][0]["text"]
        self.assertGreater(len(prompt),970_000)
        self.assertLessEqual(len(prompt),1_000_000)
        self.assertNotIn("第0問",prompt)
        self.assertIn("第51問",prompt)
        self.assertIn("件を参照",final["messages"][-1]["text"])
        self.assertEqual(final["messages"][0]["text"],"第0問")
        self.assertEqual(len(final["messages"]),106)
