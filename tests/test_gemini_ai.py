"""Exercise the Gemini Developer API adapter with synthetic HTTPS responses."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch

from ai_contract import Stopped
from gemini_ai import GeminiAI
from reading import EXTRACT, SCORE, schema


def reply(payload, status=200):
    response = BytesIO(payload if isinstance(payload, bytes) else json.dumps(payload).encode())
    response.status = status
    return response


def stream(*events):
    return reply(b"".join(b"data: " + json.dumps(e, ensure_ascii=False).encode() + b"\r\n\r\n"
                          for e in events))


def chunk(text, **fields):
    return dict(candidates=[dict(content=dict(parts=[dict(text=text)]), **fields)])


def model(slug):
    return dict(name="models/" + slug, displayName="Demo", supportedGenerationMethods=["generateContent"])


class GeminiTest(unittest.TestCase):
    def setUp(self):
        self.https = self.enterContext(patch("vendor_http.HTTPSConnection"))
        self.conn = self.https.return_value
        self.ai = GeminiAI(lambda:"dummy-key")
        self.conn.getresponse.return_value = reply(dict(models=[
            model("gemini-3-pro-preview"), model("gemini-3.6-flash"), model("gemini-2.5-pro"),
            model("gemini-3.1-flash-lite-image"), model("gemini-embedding-001"),
            model("../bad"), dict(name="models/gemini-2.5-flash")]))
        self.ai.refresh()

    def body(self):
        method, path, raw, headers = self.conn.request.call_args.args
        self.assertEqual(method, "POST")
        self.assertTrue(path.endswith(":streamGenerateContent?alt=sse"))
        self.assertNotIn("dummy-key", path)
        self.assertNotIn(b"dummy-key", raw)
        self.assertEqual(headers["x-goog-api-key"], "dummy-key")
        self.assertNotIn("Authorization", headers)
        return json.loads(raw)

    def test_list_and_pagination(self):
        self.assertEqual([m["id"] for m in self.ai.models],
                         ["gemini-3.6-flash", "gemini-2.5-pro", "gemini-3-pro-preview"])
        self.assertNotIn("medium", self.ai.models[-1]["efforts"])
        self.assertFalse(self.ai.models[0]["search"])
        self.assertEqual(self.https.call_args.args[0], "generativelanguage.googleapis.com")
        self.assertEqual(self.conn.request.call_args.kwargs["headers"], {"x-goog-api-key":"dummy-key"})
        self.conn.getresponse.side_effect = [
            reply(dict(models=[model("gemini-4-neon")],nextPageToken="a+b=")),
            reply(dict(models=[model("gemini-flash-latest")]))]
        self.assertEqual(len(self.ai.refresh()), 2)
        self.assertIn("xhigh", self.ai.models[0]["efforts"])
        self.assertIn("pageToken=a%2Bb%3D", self.conn.request.call_args.args[1])

    def test_stateless_stream_image_and_no_search(self):
        self.conn.getresponse.return_value = stream(
            dict(candidates=[dict(content=dict(parts=[dict(text="非表示", thought=True)]))]),
            chunk("桜"), chunk("です", finishReason="STOP",
                              citationMetadata=dict(citationSources=[dict(uri="https://example.org/")])))
        seen = []
        with TemporaryDirectory() as folder:
            image = Path(folder) / "架空.jpg"
            image.write_bytes(b"AB")
            result = self.ai.ask("検索して", session="previous-session", images=[image],
                                 effort="low", emit=lambda *pair:seen.append(pair))
        self.assertEqual(seen, [("text","桜"),("text","桜です"),("search",False)])
        self.assertIn("検索を実行していません", result)
        self.assertIn("https://example.org/", result)
        body = self.body()
        self.assertNotIn("previous-session", str(body))
        self.assertNotIn("tools",body)
        self.assertIn("Web 検索はできません",body["systemInstruction"]["parts"][0]["text"])
        self.assertEqual(body["contents"][0]["parts"][1]["inlineData"],dict(data="QUI=",mimeType="image/jpeg"))
        self.assertEqual(body["generationConfig"]["thinkingConfig"],dict(thinkingLevel="LOW"))

    def test_topic_extraction_and_score(self):
        data = dict(topics=[dict(title="誰の庭？", origin="self", evidence="庭", rationale="理由",
                                focus="所有者",score=None)])
        self.conn.getresponse.return_value = stream(chunk(json.dumps(data), finishReason="STOP"))
        self.assertEqual(self.ai.ask("議題",schema=EXTRACT,model="gemini-2.5-pro",effort="medium"),data)
        config = self.body()["generationConfig"]
        self.assertEqual(config["thinkingConfig"],dict(thinkingBudget=4096))
        self.assertEqual(config["responseJsonSchema"],EXTRACT)
        self.assertEqual(config["responseMimeType"],"application/json")
        self.conn.getresponse.return_value = stream(chunk('{"score":7}',finishReason="STOP"))
        with self.assertRaisesRegex(ValueError,"構造化"):
            self.ai.ask("採点",schema=schema(score=SCORE))

    def test_failure_does_not_expose_input_or_partial_response(self):
        for response in [reply(b"dummy-key",403), stream(dict(error="dummy-key")),
                         stream(dict(promptFeedback=dict(blockReason="SAFETY"))),
                         stream(chunk("dummy-key",finishReason="MAX_TOKENS")), stream(chunk("途中"))]:
            self.conn.getresponse.return_value = response
            with self.assertRaises(ValueError) as caught:
                self.ai.ask("ダミー資料")
            self.assertNotIn("dummy-key",str(caught.exception))
            self.assertNotIn("ダミー資料",str(caught.exception))

    def test_invalid_input_and_stop(self):
        for opts in (dict(model="unknown"), dict(effort="xhigh"), dict(images=[Path("a.gif")])):
            with self.assertRaises(ValueError):
                self.ai.ask("質問",**opts)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Stopped):
            self.ai.ask("質問",stop=stop)
        self.assertEqual(self.conn.request.call_count,1)
        stop.clear()
        self.conn.getresponse.return_value = stream(chunk("先頭"),chunk("続き",finishReason="STOP"))
        with self.assertRaises(Stopped):
            self.ai.ask("質問",stop=stop,emit=lambda *_: stop.set())
