"""Exercise both /v1 protocols using a fake HTTPSConnection only."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from responses_ai import ResponsesAI, Stopped
from reading import schema, SCORE


def events(*items):
    return b": keep-alive\r\n" + b"".join(
        b"event: " + item["type"].encode() + b"\r\ndata: " +
        json.dumps(item, ensure_ascii=False).encode() + b"\r\n\r\n" for item in items)


def completed(text, annotations=None):
    item = dict(type="message", content=[dict(type="output_text", text=text, annotations=annotations or [])])
    return dict(type="response.completed", response=dict(status="completed", output=[item]))


class ResponsesTests(unittest.TestCase):
    def setUp(self):
        conn = patch("vendor_http.HTTPSConnection")
        self.https = conn.start()
        self.addCleanup(conn.stop)
        self.conn = self.https.return_value
        self.ai = ResponsesAI("chatgpt", lambda: "mock-token")
        self.reply(json.dumps(dict(models=[
            dict(visibility="hidden", slug="hidden"),
            dict(visibility="list", slug="mock", display_name="テスト用", input_modalities=["text"],
                 supported_reasoning_levels=[dict(effort="low")]),
            dict(visibility="list", slug="gpt-6-luna"),
        ])).encode())
        self.ai.refresh()

    def reply(self, body, status=200):
        res = BytesIO(body)
        res.status = status
        self.conn.getresponse.return_value = res

    def body(self):
        method, path, body, headers = self.conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/responses"))
        self.assertEqual(headers["Authorization"], "Bearer mock-token")
        return json.loads(body)

    def test_plan_catalog_and_stateless_sse(self):
        self.https.assert_called_with("api.openai.com", timeout=15)
        self.assertEqual(self.conn.request.call_args.args, ("GET","/v1/models"))
        self.assertEqual([m["id"] for m in self.ai.models],["mock","gpt-6-luna"])
        self.assertEqual(self.ai.models[0]["name"],"テスト用")
        self.reply(events(dict(type="response.output_text.delta",delta="途中"),
                          dict(type="response.web_search_call.completed"),
                          completed("結果", [dict(type="url_citation",url="https://example.org/",end_index=2)])))
        seen = []
        result = self.ai.ask("調査",session="old-codex-id",persistent=True,emit=lambda *pair:seen.append(pair))
        self.assertIn(("text","途中"), seen)
        self.assertIn(("search",True), seen)
        self.assertIn("https://example.org/", result)
        body = self.body()
        self.assertEqual((body["stream"],body["store"]),(True,False))
        self.assertEqual(body["reasoning"], {"effort":"low"})
        self.assertEqual(body["tools"],[{"type":"web_search"}])
        self.assertEqual(body["input"][0]["content"],[{"type":"input_text","text":"調査"}])
        self.assertNotIn("old-codex-id", str(body))
        self.assertNotIn("mock-token", str(body))

    def test_plan_completion_without_repeated_output(self):
        finish = dict(type="response.completed", response=dict(status="completed",output=[]))
        delta = dict(type="response.output_text.delta", delta="本文")
        done = dict(type="response.output_text.done", text="確定本文", output_index=0,content_index=0)
        item = dict(type="response.output_item.done",output_index=0,
                    item=completed("引用", [dict(type="url_citation",url="https://example.org/")])["response"]["output"][0])
        self.reply(events(delta,done,item,finish))
        self.assertIn("https://example.org/",self.ai.ask("出典"))
        self.reply(events(delta,done,finish))
        self.assertEqual(self.ai.ask("対話"), "確定本文")
        self.reply(events(delta,finish))
        self.assertEqual(self.ai.ask("対話"), "本文")
        for kind in ("response.failed","response.incomplete","response.refusal.done"):
            self.reply(events(delta,done,item,dict(type=kind)))
            with self.assertRaises(ValueError):
                self.ai.ask("対話")
        self.reply(events(delta,done,item))
        with self.assertRaises(ValueError):
            self.ai.ask("対話")

    def test_search_opt_out_applies_to_current_turn_only(self):
        for question in ("検索不要、120字以内で。", "Web検索はしないでください。"):
            self.reply(events(completed("本文からの回答")))
            self.assertEqual(self.ai.ask("今回の発言\n"+question),"本文からの回答")
            self.assertNotIn("tools",self.body())
        self.reply(events(completed("確認できません。")))
        self.assertIn("Web 検索",self.ai.ask("以前の発言：検索不要\n今回の発言\n検索して"))
        self.assertIn("tools",self.body())

    def test_api_catalog_and_images(self):
        self.ai = ResponsesAI("api", lambda: "mock-token")
        self.reply(json.dumps(dict(data=[{"id":m} for m in
            ("gpt-4.1", "gpt-5.4-mini", "text-embedding-3-small", "gpt-image-1")])).encode())
        self.ai.refresh()
        self.assertEqual([m["id"] for m in self.ai.models],["gpt-5.4-mini","gpt-4.1"])
        self.reply(events(completed("説明")))
        with TemporaryDirectory() as d:
            img = Path(d)/"画.png"
            img.write_bytes(b"AB")
            self.assertEqual(self.ai.ask("画像",images=[img],model="gpt-4.1"),"説明")
        body = self.body()
        self.assertEqual(body["input"][0]["content"][1]["image_url"], "data:image/png;base64,QUI=")
        self.assertNotIn("reasoning",body)

    def test_invalid_selection_before_sending(self):
        for opts in [dict(images=[Path("unused.jpg")]),dict(effort="high"),dict(model="hidden")]:
            with self.assertRaises(ValueError):
                self.ai.ask("未送信",**opts)
        self.conn.request.assert_called_once()

    def test_strict_json(self):
        request = schema(score=SCORE)
        self.reply(events(completed('{"score":4}')))
        self.assertEqual(self.ai.ask("採点",schema=request),dict(score=4))
        body = self.body()
        self.assertNotIn("tools",body)
        self.assertEqual(body["text"]["format"]["schema"],request)
        self.assertTrue(body["text"]["format"]["strict"])
        for value in ('{"score":9}', 'not JSON', '{}'):
            self.reply(events(completed(value)))
            with self.assertRaisesRegex(ValueError,"構造化"):
                self.ai.ask("採点",schema=request)

    def test_truncation_failures_and_http_errors(self):
        for kind in ("error","response.incomplete","response.failed","response.output_text.done"):
            self.reply(events(dict(type="response.output_text.delta",delta="途中"),
                              dict(type=kind, message="mock-token")))
            with self.assertRaises(ValueError) as e:
                self.ai.ask("入力")
            self.assertNotIn("mock-token", str(e.exception))
        for status in [302,400,401,403,429,500]:
            self.reply(b"mock-token",status)
            with self.assertRaises(ValueError) as e:
                self.ai.ask("入力")
            self.assertNotIn("mock-token", str(e.exception))

    def test_stop_during_draft(self):
        stop = threading.Event()
        self.reply(events(dict(type="response.output_text.delta",delta="途中"), completed("最終")))
        with self.assertRaises(Stopped):
            self.ai.ask("入力",stop=stop,emit=lambda *_:stop.set())
        self.conn.close.assert_called()

    def test_plan_errors_point_to_the_correct_setting(self):
        for status, message in [(403, "権限"), (429, "利用状況を管理")]:
            self.reply(b"mock-token", status)
            with self.assertRaisesRegex(ValueError, message) as err:
                self.ai.ask("入力")
            self.assertNotIn("mock-token", str(err.exception))
