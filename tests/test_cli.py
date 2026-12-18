import os
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch, MagicMock

import codex_bridge as bridge


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        stamp = patch.object(bridge, "STAMP", self.tmp / "check.json")
        stamp.start()
        self.addCleanup(stamp.stop)
        self.ai = bridge.Codex()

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
        with self.assertRaises(ValueError):
            c.initialize()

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
