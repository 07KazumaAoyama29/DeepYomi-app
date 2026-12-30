import io
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, MagicMock

import codex_bridge as bridge
import chat_skills


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        stamp = patch.object(bridge, "STAMP", self.tmp / "check.json")
        stamp.start()
        self.addCleanup(stamp.stop)
        self.ai = bridge.Codex()

    def test_cli_override_requires_an_absolute_executable(self):
        self.addCleanup(bridge.executable.cache_clear)
        bridge.executable.cache_clear()
        binary = self.tmp / "Codex 実行用.exe"
        binary.write_bytes(b"test fixture")
        binary.chmod(0o700)
        with patch.dict(os.environ, DEEPYOMI_CODEX=binary.name):
            with self.assertRaisesRegex(ValueError, "DEEPYOMI_CODEX"):
                bridge.executable()
        with patch.dict(os.environ, DEEPYOMI_CODEX=str(binary)):
            self.assertEqual(bridge.executable(), str(binary))
            if os.name == "posix":
                self.assertEqual(bridge.clean_env()["PATH"].split(os.pathsep)[0], str(binary.parent))

    @unittest.skipUnless(os.name == "posix", "macOS/Linux launcher paths")
    def test_gui_path_finds_user_cli_and_node(self):
        self.addCleanup(bridge.executable.cache_clear)
        bridge.executable.cache_clear()
        path = self.tmp / ".local/bin/codex"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"mock")
        path.chmod(0o700)
        with patch.dict(os.environ, PATH=".:relative", HOME=str(self.tmp), DEEPYOMI_CODEX=""):
            self.assertEqual(bridge.executable(), str(path))
            dirs = bridge.clean_env()["PATH"].split(os.pathsep)
            self.assertIn("/opt/homebrew/bin", dirs)
            self.assertTrue(all(Path(item).is_absolute() for item in dirs))

    def test_source_skill_locations(self):
        root = Path(__file__).resolve().parents[1]
        paths = chat_skills.roots()
        self.assertEqual(paths["Project"], root / ".agents/skills")
        self.assertEqual(paths["Workspace"], root.parent / ".agents/skills")
        self.assertTrue((paths["DeepYomi"] / "別の視点/SKILL.md").is_file())

    def test_frozen_environment_and_fingerprint(self):
        binary = self.tmp / "DeepYomi"
        binary.write_bytes(b"bundled code")
        with (patch.object(sys, "frozen", True, create=True),
              patch.object(sys, "executable", str(binary)),
              patch.object(sys, "platform", "linux"),
              patch.dict(os.environ, LD_LIBRARY_PATH="/bundle", LD_LIBRARY_PATH_ORIG="/system",
                         ANTHROPIC_API_KEY="dummy"),
              patch.object(bridge, "check_login", return_value="test"),
              patch.object(bridge, "command", return_value=["codex"]),
              patch.object(bridge, "instructions", return_value="policy")):
            env = bridge.clean_env()
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            self.assertEqual(env["LD_LIBRARY_PATH"], "/system")
            del os.environ["LD_LIBRARY_PATH_ORIG"]
            self.assertNotIn("LD_LIBRARY_PATH",bridge.clean_env())
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")
            self.assertIn("DeepYomi",chat_skills.roots())
            self.assertNotIn("Workspace",chat_skills.roots())
            before = bridge.fingerprint()
            binary.write_bytes(b"new code")
            self.assertNotEqual(before, bridge.fingerprint())

    def test_app_server_closes_its_own_process(self):
        with (patch.object(bridge, "command", return_value=["mock"]),
              patch.object(subprocess, "Popen") as spawn,
              patch.object(os, "killpg", create=True) as kill_group):
            proc = spawn.return_value
            proc.stdout = io.BytesIO()
            proc.pid = 123
            proc.wait.side_effect = [subprocess.TimeoutExpired("mock", 2), 0]
            client = bridge.Client(str(self.tmp), threading.Event())
            client.close()
            self.assertEqual(spawn.call_args.kwargs["start_new_session"], os.name == "posix")
            self.assertTrue(proc.stdout.closed)
            if os.name == "posix":
                kill_group.assert_called_once_with(proc.pid, bridge.signal.SIGKILL)
                proc.kill.assert_not_called()
            else:
                kill_group.assert_not_called()
                proc.kill.assert_called_once()

    def test_local_instructions(self):
        with patch.dict(os.environ, {"CODEX_HOME":str(self.tmp)}):
            (self.tmp/"AGENTS.md").write_text("personal", encoding="utf8")
            self.assertIn("personal",bridge.instructions())
            (self.tmp/"AGENTS.override.md").write_text("alternate", encoding="utf8")
            self.assertIn("alternate",bridge.instructions())
            self.assertNotIn("personal",bridge.instructions())
            self.assertIn("DeepYomi",bridge.instructions())

    def test_no_implicit_enable_or_api_key(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY":"dummy", "CODEX_API_KEY":"dummy"}):
            self.assertNotIn("OPENAI_API_KEY",bridge.clean_env())
            self.assertNotIn("CODEX_API_KEY",bridge.clean_env())
        with patch.object(bridge,"Client") as client:
            with self.assertRaises(ValueError):
                self.ai.ask("非公開")
            client.assert_not_called()

    def test_account_and_tool_guard(self):
        c = bridge.Client.__new__(bridge.Client)
        c.write = MagicMock()
        c.call = MagicMock(side_effect=[{},dict(account=dict(type="apiKey"))])
        with self.assertRaises(bridge.AIError) as caught:
            c.initialize()
        self.assertEqual(caught.exception.code, "auth_required")

    def test_resume_distinguishes_missing_thread_from_other_failures(self):
        for error, code in [
            (dict(message="no rollout found for thread id private"), "session_missing"),
            (dict(message="thread not found: private"), "session_missing"),
            (dict(message="private", data=dict(codexErrorInfo="unauthorized")), "auth_required"),
            (dict(message="private", data=dict(codexErrorInfo="serverOverloaded")), "service"),
            (dict(message="private"), "request"),
        ]:
            c = bridge.Client.__new__(bridge.Client)
            c.seq = 0
            c.write = MagicMock()
            c.read = MagicMock(return_value=dict(id=1, error=error))
            with self.assertRaises(bridge.AIError) as caught:
                c.call("thread/resume", threadId="private")
            self.assertEqual(caught.exception.code, code)
            self.assertFalse(caught.exception.uncertain)
            self.assertNotIn("private", str(caught.exception))
            c.write.assert_called_once()

    def test_turn_failure_uses_only_active_error_code(self):
        for info, code in [
            ("contextWindowExceeded", "input_too_long"),
            ("usageLimitExceeded", "rate_limit"),
            ("modelNotFound", "model_unavailable"),
            ("unauthorized", "auth_required"),
            ("serverOverloaded", "service"),
            (dict(responseStreamDisconnected=dict(httpStatusCode=None)), "network"),
            (dict(httpConnectionFailed=dict(httpStatusCode=403)), "permission"),
            (dict(responseTooManyFailedAttempts=dict(httpStatusCode=429)), "rate_limit"),
            (dict(unknown="private"), "request"),
        ]:
            c = bridge.Client.__new__(bridge.Client)
            failure = dict(message="private", codexErrorInfo=info)
            c.pending = [dict(method="turn/completed", params=dict(threadId="A",
                         turn=dict(id="T",status="failed",error=failure)))]
            with self.assertRaises(bridge.AIError) as caught:
                c.stream("A", "T", lambda *_:None)
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(caught.exception.uncertain, code == "network")
            self.assertNotIn("private", str(caught.exception))

        c.pending = [dict(method="error", params=dict(threadId="A", turnId=tid, willRetry=retry,
                          error=dict(codexErrorInfo=info))) for tid, retry, info in [
                          ("T",False,"contextWindowExceeded"), ("other",False,"unauthorized"),
                          ("T",True,"serverOverloaded")]]
        c.pending.append(dict(method="turn/completed", params=dict(threadId="A",
                         turn=dict(id="T",status="failed"))))
        with self.assertRaises(bridge.AIError) as caught:
            c.stream("A", "T", lambda *_:None)
        self.assertEqual(caught.exception.code, "input_too_long")

    def test_invalid_prompt_only_names_policy_for_explicit_notice(self):
        notice = "Invalid prompt: your prompt was flagged as potentially violating our usage policy."
        for error, policy in [
            (dict(message=notice + " private", codexErrorInfo="invalidPrompt"), True),
            (dict(message=notice + " private", codex_error_info="invalid_prompt"), True),
            (dict(message=notice + " private"), True),
            (dict(message="private", data=dict(message=notice)), True),
            (dict(message="private", codexErrorInfo="contentPolicyViolation"), True),
            (dict(message="private", codexErrorInfo="invalidPrompt"), False),
            (dict(message="private", data=dict(codexErrorInfo="invalidPrompt")), False),
        ]:
            with self.subTest(error=error):
                c = bridge.Client.__new__(bridge.Client)
                c.pending = [dict(method="turn/completed", params=dict(threadId="A",
                             turn=dict(id="T", status="failed", error=error)))]
                with self.assertRaises(bridge.AIError) as caught:
                    c.stream("A", "T", lambda *_: None)
                exc = caught.exception
                self.assertEqual(exc.code, "policy_blocked" if policy else "invalid_prompt")
                self.assertEqual(exc.recovery, "review_input" if policy else "check_input")
                self.assertEqual("利用ポリシー" in str(exc), policy)
                self.assertNotIn("private", str(exc))
                self.assertNotIn("利用上限", str(exc))

    def test_explicit_refusal_interrupts_announced_cli_retry_only_for_active_turn(self):
        notice = "Invalid prompt: your prompt was flagged as potentially violating our usage policy. private"
        for retry in (True, False):
            c = bridge.Client.__new__(bridge.Client)
            c.seq = 0
            c.process = MagicMock()
            c.write = MagicMock()
            c.pending = [dict(method="error", params=dict(threadId=sid, turnId=tid, willRetry=again,
                              error=dict(message=notice))) for sid, tid, again in [
                              ("B", "T", True), ("A", "other", True), ("A", "T", retry)]]
            with self.assertRaises(bridge.AIError) as caught:
                c.stream("A", "T", lambda *_: None)
            self.assertEqual(caught.exception.code, "policy_blocked")
            self.assertNotIn("private", str(caught.exception))
            self.assertEqual(c.pending, [])
            if retry:
                c.write.assert_called_once_with(dict(id=1, method="turn/interrupt",
                                                      params=dict(threadId="A", turnId="T")))
            else:
                c.write.assert_not_called()

    def test_cli_pipe_closes_before_or_after_turn(self):
        for method in ("initialize", "turn/start"):
            c = bridge.Client.__new__(bridge.Client)
            c.seq = 0
            c.write = MagicMock()
            c.deadline = float("inf")
            c.stop = threading.Event()
            c.events = MagicMock()
            c.events.get.return_value = None
            with self.assertRaises(bridge.AIError) as caught:
                c.call(method)
            self.assertEqual(caught.exception.uncertain, method == "turn/start")
            c.write.assert_called_once()

    def test_thread_tool_status(self):
        c = MagicMock()
        disabled = dict(runtimeStatus="disabled")
        c.call.return_value = dict(data=[disabled])
        bridge.check_thread_tools(c, "A")
        c.call.assert_called_once_with("mcpServerStatus/list",threadId="A")
        for state in ("connected", "starting", "notStarted", "failed", None, "unknown"):
            c.call.side_effect = [dict(data=[disabled],nextCursor="page2"),
                                  dict(data=[dict(runtimeStatus=state)])]
            with self.assertRaises(ValueError):
                bridge.check_thread_tools(c,"A")
            c.call.assert_called_with("mcpServerStatus/list",threadId="A",cursor="page2")

    def test_reject_any_environment_before_turn(self):
        with patch.object(bridge,"Client") as cls:
            c = cls.return_value
            c.initialize.return_value = [dict(id="dummy",default="low",efforts=["low"])]
            c.call.return_value = dict(thread=dict(id="A",environments=[{"environmentId":"local"}]),
                   approvalPolicy="never",modelProvider="openai",model="dummy",reasoningEffort="low",
                   sandbox=dict(type="readOnly",networkAccess=False))
            with self.assertRaisesRegex(ValueError,"隔離"):
                self.ai.ask("dummy", probe_dir=self.tmp)
            self.assertEqual(c.call.call_count,1)
            self.assertEqual(c.call.call_args.kwargs["environments"],[])
            c.call.return_value["thread"]["environments"] = []
            c.call.return_value["sandbox"]["type"] = "workspaceWrite"
            with self.assertRaisesRegex(ValueError,"隔離"):
                self.ai.ask("dummy", probe_dir=self.tmp)
            self.assertEqual(c.call.call_count,2)

    def test_resume_clears_and_rechecks_before_input(self):
        for after in ([], [{"environmentId":"local"}], None):
            with patch.object(bridge,"Client") as cls:
                c = cls.return_value
                c.initialize.return_value = [dict(id="dummy",default="low",efforts=["low"])]
                c.call.side_effect = [dict(thread=dict(id="B",environments=[{"environmentId":"local"}]),
                    approvalPolicy="never",modelProvider="openai",model="dummy",reasoningEffort="low",
                    sandbox=dict(type="readOnly",networkAccess=False)), {},
                    dict(thread=dict(id="B",environments=after)), {"data":[]},{"turn":{"id":"t"}}]
                c.stream.return_value = ("回答",False)
                if after == []:
                    self.assertEqual(self.ai.ask("dummy",probe_dir=self.tmp,session="B"),"回答")
                    self.assertEqual(c.call.call_args_list[0].kwargs["config"]["web_search"],"live")
                else:
                    with self.assertRaisesRegex(ValueError,"隔離"):
                        self.ai.ask("dummy",probe_dir=self.tmp,session="B")
                    self.assertEqual(c.call.call_count,3)
                self.assertEqual(c.call.call_args_list[1].args,("thread/settings/update",))
                self.assertEqual(c.call.call_args_list[1].kwargs,dict(threadId="B",environments=[]))
                self.assertEqual(c.call.call_args_list[2].args,("thread/read",))

    def test_resume_exact_id_and_input(self):
        with patch.object(bridge,"Client") as cls:
            c = cls.return_value
            c.initialize.return_value = [dict(id="dummy",default="low",efforts=["low","high"])]
            c.call.side_effect = [dict(thread=dict(id="B",environments=[]),
                 approvalPolicy="never",modelProvider="openai",model="dummy",reasoningEffort="high",
                 sandbox=dict(type="readOnly",networkAccess=False)), {"data":[]},{"turn":{"id":"turn1"}}]
            c.stream.return_value = ("回答", False)
            result = self.ai.ask("調べて",probe_dir=self.tmp,session="B",model="dummy",effort="high")
            self.assertIn("確認できません",result)
            calls = c.call.call_args_list
            self.assertEqual(calls[0].args[0],"thread/resume")
            self.assertEqual(calls[0].kwargs["threadId"],"B")
            self.assertEqual(calls[0].kwargs["config"]["web_search"],"live")
            self.assertNotIn("model_auto_compact_token_limit", calls[0].kwargs["config"])
            self.assertEqual(calls[2].args[0],"turn/start")
            self.assertEqual(calls[2].kwargs["effort"],"high")
            self.assertEqual(calls[2].kwargs["environments"],[])
            self.assertEqual(calls[2].kwargs["input"][0]["text"],"調べて")

    def test_stream_search_and_other_topic_ignored(self):
        def event(method,thread="A",**args):
            return dict(method=method,params=dict(threadId=thread,turnId="T",**args))
        c = bridge.Client.__new__(bridge.Client)
        c.pending = [
            event("item/agentMessage/delta","B",itemId="1",delta="別議題"),
            event("item/started",item={"type":"webSearch"}),
            event("item/agentMessage/delta",itemId="1",delta="回"),
            event("item/agentMessage/delta",itemId="1",delta="答"),
            event("turn/completed",turn=dict(id="T",status="completed"))]
        events=[]
        self.assertEqual(c.stream("A","T",lambda *x:events.append(x)),("回答",True))
        self.assertEqual(events[0],("progress","Web 検索中"))
        self.assertIn(("text","回"),events)

    def test_compaction_only_marks_completion_in_the_active_turn(self):
        def item(phase, thread="A", turn="T"):
            return dict(method="item/"+phase, params=dict(threadId=thread, turnId=turn,
                        item=dict(type="contextCompaction", id="ctx")))

        client = bridge.Client.__new__(bridge.Client)
        client.pending = [
            item("completed", thread="B"), item("completed", turn="previous"),
            item("started"), item("completed"),
            dict(method="item/agentMessage/delta", params=dict(threadId="A", turnId="T", itemId="1", delta="回答")),
            dict(method="turn/completed", params=dict(threadId="A", turn=dict(id="T",status="completed")))]
        events = []
        self.assertEqual(client.stream("A", "T", lambda *args: events.append(args)), ("回答", False))
        self.assertEqual(events, [("progress", "Codex が対話の文脈を圧縮中"), ("compacted", True),
                                  ("progress", "回答を作成中"), ("text", "回答")])

        client.pending = [item("started"), dict(method="turn/completed",
                          params=dict(threadId="A", turn=dict(id="T", status="failed")))]
        events.clear()
        with self.assertRaisesRegex(ValueError, "完了"):
            client.stream("A", "T", lambda *args: events.append(args))
        self.assertNotIn(("compacted", True), events)

    def test_stop_protocol(self):
        c = bridge.Client.__new__(bridge.Client)
        c.pending = []
        c.seq = 12
        c.write = MagicMock()
        c.process = MagicMock()
        c.stop = threading.Event()
        c.stop.set()
        c.deadline = float("inf")
        with self.assertRaises(bridge.Stopped):
            c.stream("A","T",lambda *_:None)
        c.write.assert_called_once_with({"id":13,"method":"turn/interrupt","params":{"threadId":"A","turnId":"T"}})
