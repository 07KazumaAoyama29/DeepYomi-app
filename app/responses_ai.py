"""Stateless Responses API transport for ChatGPT plan and API-key connections."""
import base64
import json
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

from vendor_http import LABELS, request, events, structured, vendor_error
from ai_contract import RESELECT, Stopped
from ai_errors import AIError, blocked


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


def _compaction_tail(output):
    """A self-contained prefix for stateless replay, never part of the displayed answer."""
    for index in reversed(range(len(output))):
        if output[index]["type"] == "compaction":
            break
    else:
        return None
    tail = output[index:]
    for item in tail:
        kind = item["type"]
        if item.get("status", "completed") != "completed":
            return None
        if kind in ("compaction", "reasoning"):
            encrypted = item.get("encrypted_content")
            if not isinstance(encrypted, str) or not encrypted.strip():
                return None
        elif kind == "message":
            if (item.get("role") != "assistant" or not item.get("content")
                    or any(p["type"] != "output_text" or not isinstance(p.get("text"), str)
                           for p in item["content"])):
                return None
        elif kind == "configuration_update":
            if item.get("tools") or not any(isinstance(item.get(k), dict) for k in ("reasoning", "text")):
                return None
        elif kind == "web_search_call":
            if not item.get("id") or (item.get("action") is not None and not isinstance(item["action"], dict)):
                return None
        else:
            # Do not carry unknown tool calls or partial streams into the next turn.
            return None
    return tail


def _stream(response, emit, stop, mode):
    draft, searched = "", False
    items, texts = {}, {}
    for event in events(response, stop):
        kind = event["type"]
        if kind == "response.output_text.delta":
            draft += event["delta"]
            emit("text", draft)
        elif kind == "response.output_text.done" and event.get("text"):
            texts[event.get("output_index",0), event.get("content_index",0)] = event["text"]
        elif kind in ("response.output_item.added", "response.output_item.done") and event.get("item"):
            item = event["item"]
            if item["type"] == "message" and any(p["type"] == "refusal" for p in item.get("content", [])):
                raise blocked(LABELS[mode])
            if kind == "response.output_item.done":
                items[event.get("output_index",len(items))] = item
        elif kind in ("response.refusal.delta", "response.refusal.done") or (
                kind in ("response.content_part.added", "response.content_part.done")
                and event.get("part", {}).get("type") == "refusal"):
            raise blocked(LABELS[mode])
        elif kind == "response.web_search_call.in_progress":
            emit("progress", "Web 検索中")
        elif kind == "response.web_search_call.completed":
            searched = True
            emit("progress", "回答を作成中")
        elif kind in ("response.failed", "response.incomplete", "error"):
            result = event.get("response") or event
            raise vendor_error(mode, detail=result.get("error") or result)
        elif kind == "response.completed":
            result = event["response"]
            if result.get("status") != "completed" or result.get("error"):
                raise vendor_error(mode, detail=result.get("error") or result)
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
                            raise blocked(LABELS[mode])
                        if part["type"] == "output_text":
                            parts.append(_cited_text(part))
            answer = "\n\n".join(parts)
            if not answer.strip():
                answer = "\n\n".join(texts[i] for i in sorted(texts)) or draft
            if not answer.strip():
                raise AIError("protocol", STREAM_ERROR)
            emit("search", searched)
            # A delta-only answer cannot be placed before or after a compaction
            # item reliably. Keep local history instead of dropping that answer.
            return answer, searched, output if parts else []
    raise AIError("network", "回答の受信が途中で終了しました。接続を確認してください。", uncertain=True)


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
            raise AIError("model_unavailable", "利用できる読書対話用モデルがありません。アカウントの権限を確認してください。")
        if self.mode == "api":
            # Prefer a cost-efficient alias over an arbitrary snapshot.
            preferred = ("gpt-6-luna", "gpt-5.4-mini", "gpt-5-mini", "gpt-4.1-mini")
            models.sort(key=lambda m: (preferred.index(m["id"]) if m["id"] in preferred else len(preferred),
                                       bool(re.search(r"-\d{4}-", m["id"])), m["id"]))
        self.models = models
        self.notice = "ChatGPT プランを使用中" if self.mode == "chatgpt" else "OpenAI API 使用中（従量課金）"
        return models

    def ask(self, prompt, *, model="", effort="", session=None, images=(), schema=None,
            stop=None, emit=lambda *_: None, persistent=False, probe_dir=None, compact_input=None):
        # No remote session and no implicit transfer of the user's global Codex instructions.
        stop = stop or threading.Event()
        if stop.is_set():
            raise Stopped()
        choice = next((m for m in self.models if not model or m["id"] == model), None)
        if not choice or effort and effort not in choice["efforts"]:
            raise AIError("model_unavailable", RESELECT)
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
        compact = isinstance(compact_input, list) and schema is None
        if compact:
            body["input"] = compact_input + body["input"]
            body["context_management"] = [dict(type="compaction", compact_threshold=20000)]
            body["include"] = ["reasoning.encrypted_content"]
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
            answer, searched, output = _stream(response, emit, stop, self.mode)
        if compact and not stop.is_set():
            tail = _compaction_tail(output)
            if tail:
                emit("compaction", tail)
        if schema:
            return structured(answer, schema)
        if not no_search and not searched and re.search(r"検索|調査|調べて|出典|裏付け|ファクトチェック|ウェブ|web\b|search\b|最新情報", question, re.I):
            answer += "\n\n※ Web 検索の実行は確認できません。"
        elif searched and not re.search(r"https?://", answer):
            answer += "\n\n※ 検索結果の出典 URL は未確認です。"
        return answer
