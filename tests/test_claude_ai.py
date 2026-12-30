"""Offline Claude Messages and Models fixtures. No API credentials required."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from ai_contract import Stopped
from claude_ai import ClaudeAI
from reading import EXTRACT, SCORE, schema


def reply(body, status=200):
    stream = BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    stream.status = status
    return stream


def block(index, kind, **fields):
    return dict(type="content_block_start", index=index, content_block=dict(type=kind, **fields))


def delta(index, kind, **fields):
    return dict(type="content_block_delta", index=index, delta=dict(type=kind, **fields))


def end(index):
    return dict(type="content_block_stop", index=index)


def message(*parts, reason="end_turn", complete=True):
    chunks = [dict(type="message_start", message=dict(content=[])), *parts,
              dict(type="message_delta", delta=dict(stop_reason=reason))]
    if complete:
        chunks.append(dict(type="message_stop"))
    return reply(b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks))


def answer(text, **options):
    return message(block(0,"text",text=""), delta(0,"text_delta",text=text), end(0), **options)


class ClaudeTest(unittest.TestCase):
    def test_http_and_stream_recovery(self):
        from ai_errors import AIError
        for response, code in [
            (reply(dict(error=dict(type="invalid_request_error", message="prompt is too long: private")), 400),
             "input_too_long"),
            (reply(b"private", 401), "invalid_key"),
            (message(dict(type="error", error=dict(type="overloaded_error", message="private"))), "service"),
            (answer("途中", complete=False), "network"),
        ]:
            self.conn.getresponse.return_value = response
            with self.assertRaises(AIError) as caught:
                self.ai.ask("対話")
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn("private", str(caught.exception))

    def setUp(self):
        self.https = self.enterContext(patch("vendor_http.HTTPSConnection"))
        self.conn = self.https.return_value
        self.ai = ClaudeAI(lambda: "demo-only")
        flag = {"supported": True}
        caps = dict(effort=dict(supported=True, low=flag, medium=flag, high={"supported":False}),
                    image_input=flag, thinking=dict(types=dict(adaptive=flag)),
                    server_tools=dict(web_search=flag), structured_outputs=flag)
        catalog = [
            dict(id="claude-sample", display_name="Sample", capabilities=caps, max_tokens=5120),
            dict(id="claude-other", capabilities={}),
            dict(id="claude-legacy", capabilities=dict(structured_outputs={"supported":False})),
            dict(id="claude-old", lifecycle="deprecated")]
        self.conn.getresponse.return_value = reply(dict(data=catalog))
        self.ai.refresh()

    def body(self):
        method, path, payload, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/messages"))
        self.assertEqual(headers["x-api-key"], "demo-only")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn(b"demo-only", payload)
        return json.loads(payload)

    def test_catalog_and_pagination(self):
        self.https.assert_called_with("api.anthropic.com",timeout=15)
        self.assertEqual(self.conn.request.call_args.args, ("GET","/v1/models?limit=100"))
        self.assertEqual(self.conn.request.call_args.kwargs["headers"]["x-api-key"],"demo-only")
        self.assertEqual([m["id"] for m in self.ai.models], ["claude-sample", "claude-other"])
        self.assertEqual(self.ai.models[0]["efforts"], ["low","medium"])
        self.conn.getresponse.side_effect = [reply(dict(data=[],has_more=True,last_id="m&c")),
                                             reply(dict(data=[dict(id="claude-model")]))]
        self.assertEqual(self.ai.refresh()[0]["id"], "claude-model")
        self.assertIn("after_id=m%26c", self.conn.request.call_args.args[1])

    def test_text_images_and_hidden_thinking(self):
        self.conn.getresponse.return_value = message(
            block(0,"thinking"),delta(0,"thinking_delta",thinking="private"),end(0),
            block(1,"text",text=""),delta(1,"text_delta",text="最初"),delta(1,"text_delta",text="の回答"),end(1))
        seen = []
        with TemporaryDirectory() as root:
            image = Path(root)/"画像.png"
            image.write_bytes(b"AB")
            result = self.ai.ask("検討", session="codex-only", images=[image], effort="low",
                                 emit=lambda *args: seen.append(args))
        self.assertEqual(result, "最初の回答")
        self.assertEqual(seen,[("text","最初"),("text","最初の回答"),("search",False)])
        body = self.body()
        self.assertEqual(body["thinking"], {"type":"adaptive"})
        self.assertEqual(body["output_config"], {"effort":"low"})
        self.assertEqual(body["max_tokens"], 5120)
        self.assertTrue(body["stream"])
        self.assertIn("DeepYomi",body["system"])
        self.assertNotIn("tools", body)
        self.assertNotIn("codex-only",str(body))
        content = body["messages"][0]["content"]
        self.assertEqual(content[0]["source"],dict(type="base64",media_type="image/png",data="QUI="))
        self.assertEqual(content[1],dict(type="text",text="検討"))

    def test_structured_topics_and_validation(self):
        data = dict(topics=[dict(title="問い",origin="self",score=None,rationale="理由",focus="検討",evidence="記録")])
        self.conn.getresponse.return_value = answer(json.dumps(data))
        self.assertEqual(self.ai.ask("抽出",schema=EXTRACT), data)
        body = self.body()
        fmt = body["output_config"]["format"]
        self.assertEqual(fmt["type"],"json_schema")
        self.assertNotIn("minimum",str(fmt))
        self.assertNotIn("tools",body)
        self.assertIn("minimum",SCORE)
        self.conn.getresponse.return_value = answer('{"score":0}')
        with self.assertRaisesRegex(ValueError, "構造化"):
            self.ai.ask("採点",schema=schema(score=SCORE))
        self.conn.getresponse.return_value = answer("回答")
        self.ai.ask("質問",model="claude-other")
        self.assertNotIn("thinking",self.body())
        self.assertNotIn("output_config",self.body())

    def test_search_and_attribution(self):
        self.conn.getresponse.return_value = message(
            block(0,"server_tool_use",name="web_search"),end(0),
            block(1,"web_search_tool_result", content=[dict(type="web_search_result")]),end(1),
            block(2,"text"),delta(2,"text_delta",text="紹介"),
            delta(2,"citations_delta",citation=dict(type="web_search_result_location",url="https://example.org/")),
            delta(2,"citations_delta",citation=dict(type="web_search_result_location",url="javascript:invalid")),
            end(2))
        seen = []
        result = self.ai.ask("調べる",web=True,emit=lambda *pair:seen.append(pair))
        self.assertIn("https://example.org/",result)
        self.assertNotIn("javascript:",result)
        self.assertIn(("search",True),seen)
        self.assertEqual(self.body()["tools"],[dict(type="web_search_20250305",name="web_search",max_uses=3)])
        self.conn.getresponse.return_value = answer("わかりません")
        self.assertIn("確認できません",self.ai.ask("検索",web=True))

    def test_limits_and_cancellation_before_send(self):
        for params in [dict(effort="high"),dict(model="unknown"),dict(model="claude-other",web=True),
                       dict(web=True,schema=EXTRACT),dict(images=[Path("unknown.gif")])]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.ai.ask("質問",**params)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Stopped):
            self.ai.ask("停止",stop=stop)
        self.assertEqual(self.conn.request.call_count,1)
        stop.clear()
        self.conn.getresponse.return_value = answer("回答")
        with self.assertRaises(Stopped):
            self.ai.ask("停止",stop=stop,emit=lambda *_:stop.set())

    def test_reject_partial_or_failed_response(self):
        for res in [answer("途中",complete=False),answer("途中",reason="max_tokens"),
                    answer("一時停止",reason="pause_turn"),answer("拒否",reason="refusal"),
                    message(dict(type="error",error=dict(message="private"))),
                    reply(b"private",401)]:
            self.conn.getresponse.return_value = res
            with self.assertRaises(ValueError) as caught:
                self.ai.ask("質問")
            self.assertNotIn("private",str(caught.exception))

    def test_refusal_blocks_automatic_and_structured_retries(self):
        from ai_errors import AIError
        for result in [message(reason="refusal"), message(reason="refusal", complete=False),
                       message(dict(type="error", error=dict(type="refusal", message="private")))]:
            self.conn.getresponse.return_value = result
            before = self.conn.request.call_count
            with self.assertRaises(AIError) as caught:
                self.ai.ask("質問", schema=EXTRACT)
            self.assertEqual(self.conn.request.call_count, before + 1)
            self.assertEqual(caught.exception.code, "policy_blocked")
            self.assertEqual(caught.exception.recovery, "review_input")
            self.assertIn("拒否", str(caught.exception))
            self.assertNotIn("private", str(caught.exception))
