"""Stateless Responses API transport for ChatGPT plan and API-key connections."""
import base64
from contextlib import contextmanager
from http.client import HTTPSConnection, HTTPException
import json
from pathlib import Path
import re
import socket
import threading
import time
from urllib.parse import urlsplit

import jsonschema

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


def _http_error(status, mode):
    if status == 401:
        return "ChatGPT に再ログインしてください。" if mode == "chatgpt" else "OpenAI API キーを確認してください。"
    if status == 429:
        return ("ChatGPT の利用上限を確認してください。" if mode == "chatgpt" else
                "OpenAI API の利用上限・残高を確認し、時間を置いて再試行してください。")
    if status in (400, 403, 404, 422):
        return f"OpenAI が要求を受け付けませんでした（{status}）。権限・モデル・Thinking・検索・入力の長さを確認してください。"
    return f"OpenAI に接続できませんでした（{status}）。時間を置いて再試行してください。"


def _watch(sock, stop, finished):
    # Interrupt even a blocked read, with no polling of partial HTTPS records.
    deadline = time.monotonic() + 300
    while not finished.wait(.15):
        if stop.is_set() or time.monotonic() >= deadline:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return


@contextmanager
def _request(mode, token, body=None, stop=None):
    secret = token()
    if not secret or not secret.isascii() or not secret.isprintable():
        raise ValueError("OpenAI の認証情報を確認してください。")
    conn = HTTPSConnection("api.openai.com", timeout=15)
    finished = threading.Event()
    try:
        conn.connect()
        if stop is not None:
            if stop.is_set():
                raise Stopped()
            conn.sock.settimeout(120)
            threading.Thread(target=_watch, args=(conn.sock,stop,finished), daemon=True).start()
        headers = {"Authorization": "Bearer " + secret}
        if body is None:
            conn.request("GET", "/v1/models", headers=headers)
        else:
            headers.update({"Content-Type": "application/json", "Accept": "text/event-stream"})
            conn.request("POST", "/v1/responses", json.dumps(body,ensure_ascii=False).encode(), headers)
        # http.client never follows redirects, even for credential-bearing GETs.
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError(_http_error(response.status,mode))
            yield response
    except (OSError, HTTPException, UnicodeError):
        raise ValueError("OpenAI との通信が中断しました。接続を確認してください。") from None
    except (json.JSONDecodeError, TypeError, KeyError, AttributeError):
        raise ValueError(BAD_RESPONSE) from None
    finally:
        finished.set()
        conn.close()
        if stop is not None and stop.is_set():
            raise Stopped()


def _events(response, stop):
    data = []
    for line in response:
        if stop.is_set():
            raise Stopped()
        if line.startswith(b"data:"):
            data.append(line[5:].lstrip())
        elif not line.strip() and data:
            payload = b"".join(data).strip()
            data.clear()
            if payload == b"[DONE]":
                return
            yield json.loads(payload)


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


def _structured(answer, schema):
    try:
        data = json.loads(answer)
        jsonschema.Draft202012Validator(schema).validate(data)
        return data
    except (ValueError, jsonschema.ValidationError):
        raise ValueError("AI の構造化出力を読み取れません。再試行してください。") from None


def _stream(response, emit, stop):
    draft, searched = "", False
    for event in _events(response, stop):
        kind = event["type"]
        if kind == "response.output_text.delta":
            draft += event["delta"]
            emit("text", draft)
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
            for item in result["output"]:
                if item["type"] == "web_search_call" and item.get("status") == "completed":
                    searched = True
                if item["type"] == "message":
                    for part in item["content"]:
                        if part["type"] == "refusal":
                            raise ValueError("この内容には回答できませんでした。")
                        if part["type"] == "output_text":
                            parts.append(_cited_text(part))
            answer = "\n\n".join(parts)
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
        with _request(self.mode,self.token) as response:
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
        if schema:
            body["text"] = dict(format=dict(type="json_schema", name="reading", strict=True, schema=schema))
        else:
            body["tools"] = [dict(type="web_search")]
        with _request(self.mode,self.token,body,stop) as response:
            answer, searched = _stream(response, emit, stop)
        if schema:
            return _structured(answer, schema)
        question = prompt.rsplit("今回の発言\n",1)[-1]
        if not searched and re.search(r"検索|調査|調べて|出典|裏付け|ファクトチェック|ウェブ|web\b|search\b|最新情報", question, re.I):
            answer += "\n\n※ Web 検索の実行は確認できません。"
        elif searched and not re.search(r"https?://", answer):
            answer += "\n\n※ 検索結果の出典 URL は未確認です。"
        return answer
