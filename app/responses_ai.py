"""Stateless Responses API transport for ChatGPT plan and API-key connections."""
import base64
import json
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

from vendor_http import request, events, structured
from ai_contract import RESELECT, Stopped


POLICY = Path(__file__).with_name("AGENTS.md")
STREAM_ERROR = "回答を完了できませんでした。接続と利用上限を確認してください。"
BAD_RESPONSE = "OpenAI の応答形式を確認できません。モデルと接続を確認してください。"
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
MIME = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp"}


def _model(item, mode):
    # API-key catalogs also list embeddings, audio, and other unrelated endpoints.
    if mode == "api":
        slug = item.get("id", "")
        if not re.fullmatch(r"gpt-(?:4(?:o|\.1)|5(?:\.\d+)?|6(?:\.\d+)?(?:-(?:luna|terra|sol|astra))?)"
                            r"(?:-mini|-nano)?(?:-\d{4}-\d{2}-\d{2})?", slug):
            return None
    else:
        if item.get("visibility") != "list":
            return None
        slug = item["slug"]
    if not isinstance(slug, str) or not slug:
        raise ValueError(BAD_RESPONSE)
    levels = item.get("supported_reasoning_levels") or []
    declared = [l.get("effort") if isinstance(l, dict) else l for l in levels]
    efforts = [e for e in declared if e in EFFORTS]
    default = item.get("default_reasoning_level")
    if not efforts:
        # Only expose a conservative subset when the catalog has no capabilities.
        efforts = ["low", "medium", "high"] if slug.startswith(("gpt-5", "gpt-6")) else ["auto"]
    if default not in efforts:
        default = "medium" if "medium" in efforts else efforts[0]
    return dict(id=slug, name=item.get("display_name") or slug, efforts=efforts, default=default,
                images="image" in item.get("input_modalities", ["text","image"]))


def _cited_text(part):
    text = part["text"]
    inserts = {}
    for a in part.get("annotations", []):
        if a.get("type") != "url_citation":
            continue
        url = a.get("url", "")
        if not re.fullmatch(r"https?://[^<>\s\\]+", url) or url in text:
            continue
        try:
            parsed = urlsplit(url)
            if not parsed.hostname or parsed.username is not None:
                continue
        except ValueError:
            continue
        end = a.get("end_index", len(text))
        if not isinstance(end, int) or not 0 <= end <= len(text):
            end = len(text)
        inserts.setdefault(end, []).append(f" [出典](<{url}>)")
    for end in sorted(inserts, reverse=True):
        text = text[:end] + "".join(inserts[end]) + text[end:]
    return text


def _stream(response, emit, stop):
    draft, searched = "", False
    items, texts = {}, {}
    for event in events(response, stop):
        kind = event["type"]
        if kind == "response.output_text.delta":
            draft += event["delta"]
            emit("text", draft)
        elif kind == "response.output_text.done" and event.get("text"):
            texts[event.get("output_index",0), event.get("content_index",0)] = event["text"]
        elif kind == "response.output_item.done" and event.get("item"):
            items[event.get("output_index",len(items))] = event["item"]
        elif kind == "response.refusal.done":
            raise ValueError("この内容には回答できませんでした。")
        elif kind == "response.web_search_call.in_progress":
            emit("progress", "Web 検索中")
        elif kind == "response.web_search_call.completed":
            searched = True
            emit("progress", "回答を作成中")
        elif kind in ("response.failed", "response.incomplete", "error"):
            raise ValueError(STREAM_ERROR)
        elif kind == "response.completed":
            result = event["response"]
            if result.get("status") != "completed" or result.get("error"):
                raise ValueError(STREAM_ERROR)
            parts = []
            # ChatGPT plan streams may omit the final output snapshot.
            # Only use earlier events after a successful terminal event.
            output = result.get("output") or [items[i] for i in sorted(items)]
            for item in output:
                if item["type"] == "web_search_call" and item.get("status") == "completed":
                    searched = True
                if item["type"] == "message":
                    for part in item.get("content", []):
                        if part["type"] == "refusal":
                            raise ValueError("この内容には回答できませんでした。")
                        if part["type"] == "output_text":
                            parts.append(_cited_text(part))
            answer = "\n\n".join(parts)
            if not answer.strip():
                answer = "\n\n".join(texts[i] for i in sorted(texts)) or draft
            if not answer.strip():
                raise ValueError(STREAM_ERROR)
            emit("search", searched)
            return answer, searched
    raise ValueError(STREAM_ERROR)


class ResponsesAI:
    def __init__(self, mode, token):
        if mode not in ("api", "chatgpt"):
            raise ValueError("接続方法を選び直してください。")
        self.mode, self.token = mode, token
        self.models = []
        self.notice = "OpenAI に未接続です。設定で接続してください。"

    def refresh(self):
        self.models = []
        with request(self.mode, self.token, "GET", "/v1/models") as response:
            items = json.load(response)["models" if self.mode == "chatgpt" else "data"]
            models = [m for item in items if (m := _model(item,self.mode))]
        if not models:
            raise ValueError("利用できる読書対話用モデルがありません。アカウントの権限を確認してください。")
        if self.mode == "api":
            # Prefer a cost-efficient alias over an arbitrary snapshot.
            preferred = ("gpt-6-luna", "gpt-5.4-mini", "gpt-5-mini", "gpt-4.1-mini")
            models.sort(key=lambda m: (preferred.index(m["id"]) if m["id"] in preferred else len(preferred),
                                       bool(re.search(r"-\d{4}-", m["id"])), m["id"]))
        self.models = models
        self.notice = "ChatGPT プランを使用中" if self.mode == "chatgpt" else "OpenAI API 使用中（従量課金）"
        return models

    def ask(self, prompt, *, model="", effort="", session=None, images=(), schema=None,
            stop=None, emit=lambda *_: None, persistent=False, probe_dir=None):
        # No remote session and no implicit transfer of the user's global Codex instructions.
        stop = stop or threading.Event()
        if stop.is_set():
            raise Stopped()
        choice = next((m for m in self.models if not model or m["id"] == model), None)
        if not choice or effort and effort not in choice["efforts"]:
            raise ValueError(RESELECT)
        if images and not choice["images"]:
            raise ValueError("このモデルは画像を参照できません。モデルを変更してください。")
        content = [dict(type="input_text", text=prompt)]
        for path in images:
            mime = MIME.get(path.suffix.lower())
            if not mime:
                raise ValueError("画像形式を確認してください。")
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            content.append(dict(type="input_image", image_url=f"data:image/{mime};base64,{data}"))
        body = dict(model=choice["id"], store=False, stream=True,
                    instructions=POLICY.read_text(encoding="utf8"),
                    input=[dict(role="user", content=content)])
        effort = effort or choice["default"]
        if effort != "auto":
            body["reasoning"] = dict(effort=effort)
        question = prompt.rsplit("今回の発言\n",1)[-1]
        no_search = "今回の発言\n" in prompt and bool(re.search(
            r"検索\s*(?:は|を|が)?\s*(?:不要|なし|禁止|しないで|せずに|要らない|いらない)", question))
        if schema:
            body["text"] = dict(format=dict(type="json_schema", name="reading", strict=True, schema=schema))
        elif not no_search:
            body["tools"] = [dict(type="web_search")]
        else:
            body["instructions"] += "\n今回は外部検索を行わず、提供された情報を使って回答する。"
        with request(self.mode, self.token, "POST", "/v1/responses", body, stop) as response:
            answer, searched = _stream(response, emit, stop)
        if schema:
            return structured(answer, schema)
        if not no_search and not searched and re.search(r"検索|調査|調べて|出典|裏付け|ファクトチェック|ウェブ|web\b|search\b|最新情報", question, re.I):
            answer += "\n\n※ Web 検索の実行は確認できません。"
        elif searched and not re.search(r"https?://", answer):
            answer += "\n\n※ 検索結果の出典 URL は未確認です。"
        return answer
