"""Direct Anthropic Messages API. Local history is already part of the prompt."""
import base64
import json
from pathlib import Path
import re
import threading
from urllib.parse import urlencode, urlsplit

from ai_contract import RESELECT, Stopped
from ai_errors import AIError
from vendor_http import events, request, structured, vendor_error


POLICY = Path(__file__).with_name("AGENTS.md")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MIME = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp"}
INCOMPLETE = "Claude の回答が完了しませんでした。入力の長さや接続状況を確認してください。"


def _model(item):
    slug = item["id"]
    if not slug.startswith("claude-") or item.get("lifecycle", "active") != "active":
        return None
    caps = item.get("capabilities") or {}
    if caps.get("structured_outputs", {}).get("supported") is False:
        return None  # Topic extraction, ratings and reviews need JSON outputs.
    efforts = caps.get("effort", {})
    levels = [e for e in EFFORTS if efforts.get(e, {}).get("supported")] or ["auto"]
    return dict(id=slug, name=item.get("display_name") or slug, efforts=levels,
                default="medium" if "medium" in levels else levels[0],
                images=bool(caps.get("image_input", {}).get("supported")),
                adaptive=bool(caps.get("thinking", {}).get("types", {}).get("adaptive", {}).get("supported")),
                search=bool(caps.get("server_tools", {}).get("web_search", {}).get("supported")),
                max_tokens=item.get("max_tokens") or 8192)


def _wire_schema(node):
    # Claude does not accept minimum/maximum. Express DeepYomi's nullable rating
    # as an exact finite choice and validate against the original schema locally.
    if isinstance(node, list):
        return [_wire_schema(value) for value in node]
    if not isinstance(node, dict):
        return node
    if node == {"type": ["integer", "null"], "minimum": 1, "maximum": 5}:
        return {"anyOf": [{"type": "integer", "enum": [1, 2, 3, 4, 5]}, {"type": "null"}]}
    return {key: _wire_schema(value) for key, value in node.items()}


def _image(path):
    mime = MIME.get(path.suffix.lower())
    if not mime:
        raise ValueError("Claude に送る画像の形式を確認してください。")
    image = base64.b64encode(path.read_bytes())
    if len(image) > 10_000_000:
        raise ValueError("Claude に送る画像は1枚あたり Base64 変換後 10 MB 以内にしてください。")
    return dict(type="image", source=dict(type="base64", media_type=f"image/{mime}",
                                          data=image.decode("ascii")))


def _citation(citation):
    url = citation.get("url", "")
    if citation.get("type") != "web_search_result_location" or not re.fullmatch(r"https?://[^<>\s\\]+", url):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.hostname and parsed.username is None:
            return url
    except ValueError:
        pass
    return None


def _stream(response, emit, stop, web):
    text, reason, sources = "", None, []
    searched = False
    for event in events(response, stop):
        if stop.is_set():
            raise Stopped()
        kind = event["type"]
        if kind == "content_block_start":
            block = event["content_block"]
            if block["type"] == "text":
                if text and not text.endswith("\n"):
                    text += "\n\n"
                text += block.get("text", "")
                sources = [_citation(item) for item in block.get("citations") or []]
            elif block["type"] == "server_tool_use" and block.get("name") == "web_search":
                emit("progress", "Web 検索中")
            elif block["type"] == "web_search_tool_result":
                results = block.get("content")
                if isinstance(results, list) and any(r.get("type") == "web_search_result" for r in results):
                    searched = True
                emit("progress", "回答を作成中")
        elif kind == "content_block_delta":
            delta = event["delta"]
            if delta["type"] == "text_delta":
                text += delta["text"]
                emit("text", text)
            elif delta["type"] == "citations_delta":
                sources.append(_citation(delta["citation"]))
        elif kind == "content_block_stop":
            for url in dict.fromkeys(sources):
                if url:
                    searched = True
                    text += f" [出典](<{url}>)"
            sources.clear()
        elif kind == "message_delta":
            reason = event["delta"].get("stop_reason") or reason
        elif kind == "error":
            raise vendor_error("claude", detail=event.get("error"))
        elif kind == "message_stop":
            if reason == "refusal":
                raise ValueError("Claude はこの内容への回答を拒否しました。")
            if reason == "model_context_window_exceeded":
                raise vendor_error("claude", 413)
            if reason != "end_turn" or not text.strip():
                raise AIError("protocol", INCOMPLETE)
            emit("search", searched)
            if web and not searched:
                text += "\n\n※ Claude の Web 検索結果は確認できませんでした。"
            elif searched and not re.search("https?://", text):
                text += "\n\n※ 検索結果の出典 URL は未確認です。"
            return text
    raise AIError("network", "Claude の回答の受信が途中で終了しました。接続を確認してください。", uncertain=True)


class ClaudeAI:
    def __init__(self, token):
        self.token = token
        self.models = []
        self.notice = "Claude API に未接続です。"

    def refresh(self):
        self.models = []
        models, cursors = [], set()
        query = {"limit": 100}
        while True:
            with request("claude", self.token, "GET", "/v1/models?" + urlencode(query)) as response:
                page = json.load(response)
                for item in page["data"]:
                    model = _model(item)
                    if model:
                        models.append(model)
                if not page.get("has_more"):
                    break
                cursor = page.get("last_id")
                if not cursor or cursor in cursors:
                    raise ValueError("Claude のモデル一覧を取得できませんでした。")
                cursors.add(cursor)
                query["after_id"] = cursor
        if not models:
            raise AIError("model_unavailable", "利用可能な Claude モデルがありません。API の権限を確認してください。")
        self.models = models
        self.notice = "Claude API 使用中（従量課金）"
        return self.models

    def ask(self, prompt, *, model="", effort="", session=None, images=(), schema=None,
            stop=None, emit=lambda *_: None, persistent=False, web=False):
        stop = stop or threading.Event()
        if stop.is_set():
            raise Stopped()
        choice = next((m for m in self.models if not model or m["id"] == model), None)
        if not choice or effort and effort not in choice["efforts"]:
            raise AIError("model_unavailable", RESELECT)
        if images and not choice["images"]:
            raise ValueError("画像に対応する Claude モデルを選んでください。")
        if web and (schema or not choice["search"]):
            raise ValueError("この設定では Claude の Web 検索を使用できません。モデルと検索設定を確認してください。")
        content = [_image(path) for path in images]
        content.append(dict(type="text", text=prompt))
        policy = POLICY.read_text(encoding="utf8")
        if not web:
            policy += "\n今回は Web 検索を実行できない。外部資料を確認したと述べない。"
        body = dict(model=choice["id"], stream=True, system=policy,
                    max_tokens=min(choice["max_tokens"], 32768 if schema else 16384),
                    messages=[dict(role="user", content=content)])
        config = {}
        level = effort or choice["default"]
        if level != "auto":
            config["effort"] = level
        if choice["adaptive"]:
            body["thinking"] = dict(type="adaptive")
        if schema:
            config["format"] = dict(type="json_schema", schema=_wire_schema(schema))
        if config:
            body["output_config"] = config
        if web:
            body["tools"] = [dict(type="web_search_20250305", name="web_search", max_uses=3)]
        with request("claude", self.token, "POST", "/v1/messages", body=body, stop=stop) as response:
            answer = _stream(response, emit, stop, web)
        return structured(answer, schema) if schema else answer
