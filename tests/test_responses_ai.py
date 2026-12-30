"""Exercise both /v1 protocols using a fake HTTPSConnection only."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from responses_ai import ResponsesAI, Stopped
from ai_errors import AIError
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
        self.assertNotIn("context_management", body)
        self.assertNotIn("include", body)

    def test_stateless_compaction_with_ordered_replay_for_both_modes(self):
        compact = dict(type="compaction", encrypted_content="opaque-1")
        update = dict(type="configuration_update", reasoning=dict(effort="low"))
        reasoning = dict(type="reasoning", id="r1", summary=[], encrypted_content="opaque-2")
        web = dict(type="web_search_call", id="w1", status="completed", action=dict(type="search", query="本"))
        message = dict(completed("回答")["response"]["output"][0], id="m1", role="assistant", status="completed")
        tail = [compact, update, reasoning, web, message]
        output = [dict(type="compaction", encrypted_content="older"), *tail]
        for mode in ("chatgpt", "api"):
            with self.subTest(mode=mode):
                ai = ResponsesAI(mode, lambda: "mock-token")
                ai.models = self.ai.models
                seen = []
                self.reply(events(dict(type="response.completed", response=dict(status="completed", output=output))))
                answer = ai.ask("初回", compact_input=[], emit=lambda *pair: seen.append(pair))
                self.assertTrue(answer.startswith("回答"))
                self.assertNotIn("opaque", answer)
                self.assertEqual([v for k,v in seen if k == "compaction"], [tail])
                self.assertNotIn("opaque", str([v for k,v in seen if k != "compaction"]))
                body = self.body()
                self.assertTrue(body["stream"])
                self.assertFalse(body["store"])
                self.assertEqual(body["include"], ["reasoning.encrypted_content"])
                self.assertEqual(body["context_management"], [dict(type="compaction",compact_threshold=20000)])
                self.assertEqual(len(body["input"]), 1)
                self.reply(events(completed("次の回答")))
                ai.ask("続き", compact_input=tail)
                body = self.body()
                self.assertEqual(body["input"][:-1], tail)
                self.assertEqual(body["input"][-1]["content"][0]["text"], "続き")
                self.assertNotIn("previous_response_id", body)

    def test_compaction_requires_usable_items_and_successful_terminal_event(self):
        compact = dict(type="compaction", encrypted_content="opaque")
        token = dict(type="response.output_item.done", output_index=0, item=compact)
        message = dict(completed("完了")["response"]["output"][0], id="m1", role="assistant", status="completed")
        reply = dict(type="response.output_item.done", output_index=1, item=message)
        finish = dict(type="response.completed", response=dict(status="completed"))
        seen = {}
        self.reply(events(reply, token, finish))
        self.assertEqual(self.ai.ask("続き", compact_input=[], emit=seen.__setitem__), "完了")
        self.assertEqual(seen["compaction"], [compact, message])
        seen.clear()
        self.reply(events(token, dict(type="response.output_text.delta",delta="途中"), finish))
        self.assertEqual(self.ai.ask("続き",compact_input=[],emit=seen.__setitem__), "途中")
        self.assertNotIn("compaction", seen)
        for invalid in [dict(type="compaction"), dict(type="compaction",encrypted_content=" "),
                        dict(type="reasoning"), dict(type="future_tool"), dict(message,role="system")]:
            self.reply(events(token, reply, dict(type="response.output_item.done",output_index=2,item=invalid), finish))
            self.ai.ask("続き", compact_input=[], emit=seen.__setitem__)
            self.assertNotIn("compaction", seen)
        for terminal in ([], [dict(type="response.failed")], [dict(type="response.incomplete")]):
            self.reply(events(token, reply, *terminal))
            with self.assertRaises(ValueError):
                self.ai.ask("続き",compact_input=[],emit=seen.__setitem__)
            self.assertNotIn("compaction", seen)
        self.reply(events(token, reply, finish))
        self.ai.ask("対話", emit=seen.__setitem__)
        self.assertNotIn("compaction", seen)
        self.reply(events(completed('{"score":4}')))
        self.ai.ask("採点", schema=schema(score=SCORE), compact_input=[compact], emit=seen.__setitem__)
        self.assertNotIn("context_management", self.body())
        self.assertNotIn("opaque", str(self.body()))
        self.assertNotIn("compaction", seen)

    def test_compaction_does_not_retry_or_emit_after_cancellation(self):
        before = self.conn.request.call_count
        seen = {}
        self.reply(b"opaque-server-error", status=400)
        with self.assertRaises(ValueError) as failure:
            self.ai.ask("入力",compact_input=[],emit=seen.__setitem__)
        self.assertNotIn("opaque", str(failure.exception))
        self.assertEqual(self.conn.request.call_count, before + 1)
        stop = threading.Event()
        def observe(kind,value):
            seen[kind] = value
            if kind == "search":
                stop.set()
        message = dict(completed("回答")["response"]["output"][0], role="assistant")
        output = [dict(type="compaction", encrypted_content="opaque"), message]
        self.reply(events(dict(type="response.completed",response=dict(status="completed", output=output))))
        with self.assertRaises(Stopped):
            self.ai.ask("入力",compact_input=[],stop=stop,emit=observe)
        self.assertNotIn("compaction", seen)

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

    def test_stream_failures_use_safe_codes(self):
        for event, code in [
            (dict(type="error", code="rate_limit_exceeded"), "rate_limit"),
            (dict(type="response.failed", response=dict(error=dict(code="context_length_exceeded"))),
             "input_too_long"),
            (dict(type="response.incomplete", response=dict(incomplete_details=dict(reason="max_output_tokens"))),
             "protocol"),
        ]:
            self.reply(events(dict(event, message="private-detail")))
            with self.assertRaises(AIError) as caught:
                self.ai.ask("対話")
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn("private-detail", str(caught.exception))

    def test_plan_and_api_refusals_stop_without_retry_or_disclosing_details(self):
        part = dict(type="refusal", refusal="private")
        item = dict(type="message", content=[part])
        flag = dict(code="invalid_prompt", message="Your prompt was flagged as potentially violating our usage policy. private")
        for mode in ("chatgpt", "api"):
            ai = ResponsesAI(mode, lambda: "mock-token")
            ai.models = self.ai.models
            for status, body in [
                (400, json.dumps(dict(error=flag)).encode()),
                (403, json.dumps(dict(error=dict(code="content_policy_violation", message="private"))).encode()),
                (200, events(dict(type="response.failed", response=dict(error=flag)))),
                (200, events(dict(type="response.incomplete", response=dict(incomplete_details=dict(reason="content_filter"))))),
                (200, events(dict(type="response.refusal.delta", delta="private"))),
                (200, events(dict(type="response.refusal.done", refusal="private"))),
                (200, events(dict(type="response.content_part.added", part=part))),
                (200, events(dict(type="response.output_item.done", item=item))),
                (200, events(dict(type="response.completed", response=dict(status="completed", output=[item])))),
            ]:
                with self.subTest(mode=mode, status=status, body=body):
                    before = self.conn.request.call_count
                    seen = {}
                    self.reply(body, status)
                    with self.assertRaises(AIError) as caught:
                        ai.ask("入力", compact_input=[], emit=seen.__setitem__)
                    self.assertEqual(self.conn.request.call_count, before + 1)
                    self.assertEqual(caught.exception.code, "policy_blocked")
                    self.assertEqual(caught.exception.recovery, "review_input")
                    self.assertFalse(caught.exception.uncertain)
                    self.assertNotIn("private", str(caught.exception))
                    self.assertEqual(seen, {})
            self.reply(events(dict(type="error", code="invalid_prompt", message="private")))
            with self.assertRaises(AIError) as caught:
                ai.ask("入力")
            self.assertEqual(caught.exception.code, "invalid_prompt")
            self.assertNotIn("利用ポリシー", str(caught.exception))

    def test_stop_after_observed_policy_error_does_not_hide_the_refusal(self):
        stop = threading.Event()
        def failed():
            stop.set()
            res = BytesIO(b'{"error":{"code":"content_policy_violation"}}')
            res.status = 400
            return res
        self.conn.getresponse.side_effect = failed
        with self.assertRaises(AIError) as caught:
            self.ai.ask("入力", stop=stop)
        self.assertEqual(caught.exception.code, "policy_blocked")

    def test_plan_errors_point_to_the_correct_setting(self):
        for status, message in [(403, "権限"), (429, "利用状況を管理")]:
            self.reply(b"mock-token", status)
            with self.assertRaisesRegex(ValueError, message) as err:
                self.ai.ask("入力")
            self.assertNotIn("mock-token", str(err.exception))
