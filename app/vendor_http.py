"""HTTPS transport for local API adapters. Never log request data or follow redirects."""
from contextlib import contextmanager
from http.client import HTTPSConnection, HTTPException
import json
import socket
import threading
import time

import jsonschema

from ai_contract import Stopped
from ai_errors import AIError, blocked, policy_notice


HOSTS = {
    "api": "api.openai.com",
    "chatgpt": "api.openai.com",
    "claude": "api.anthropic.com",
}
LABELS = {"api": "OpenAI API", "chatgpt": "ChatGPT", "claude": "Claude API"}


def vendor_error(mode, status=None, detail=None, *, inference=True):
    """Use only known error signals. Never display or retain remote messages."""
    name = LABELS[mode]
    detail = detail if isinstance(detail, dict) else {}
    codes = {v for v in (detail.get("code"), detail.get("type")) if isinstance(v, str)}
    message = detail.get("message")
    if inference:
        incomplete = detail.get("incomplete_details")
        if (policy_notice(message) or codes & {"content_policy_violation", "policy_violation"}):
            return blocked(name, explicit=True)
        if (codes & {"content_filter", "refusal"} or
                isinstance(incomplete, dict) and incomplete.get("reason") == "content_filter"):
            return blocked(name)
    if status == 401 or (status is None and codes & {"invalid_api_key", "authentication_error", "invalid_token"}):
        if mode == "chatgpt":
            return AIError("auth_required", "ChatGPT に再ログインしてください。")
        return AIError("invalid_key", f"「保存先・AI設定」で {name} キーを確認し、再入力してください。")
    if status == 429 or codes & {"rate_limit_exceeded", "rate_limit_error", "insufficient_quota"}:
        if mode == "chatgpt":
            return AIError("rate_limit", "ChatGPT の利用上限に達した可能性があります。「利用状況を管理」でプランとアプリの上限を確認し、時間を置いて再試行してください。")
        return AIError("rate_limit", f"{name} の利用上限・残高を確認し、時間を置いて再試行してください。")
    if status == 403 or "permission_error" in codes:
        return AIError("permission", f"{name} の利用が許可されていません。アカウント・利用地域・連携の権限を確認してください。")
    too_long = isinstance(message, str) and message.lower().startswith(("prompt is too long", "input is too long"))
    if status == 413 or too_long or codes & {"context_length_exceeded", "input_too_long", "request_too_large"}:
        return AIError("input_too_long", f"{name} の入力上限を超えました。本文・添付を外すか、必要な箇所を抜粋して別の議題で続けてください。")
    if codes & {"model_not_found", "model_not_available", "unsupported_model"} or (
            inference and status == 404 and "not_found_error" in codes):
        return AIError("model_unavailable", f"{name} でモデルを利用できません。モデル一覧を更新して選び直してください。")
    if "invalid_prompt" in codes:
        return AIError("invalid_prompt", f"{name} が入力を受け付けませんでした。送信内容を確認してください。")
    if status == 408 or (status is not None and status >= 500) or codes & {"server_error", "api_error", "overloaded_error"}:
        return AIError("service", f"{name} の処理が完了しませんでした。時間を置いて再試行してください。",
                       uncertain=inference and status in (408, 502, 504))
    if status is None:
        return AIError("protocol", f"{name} の回答が完了しませんでした。接続や入力内容を確認してください。")
    return AIError("request", f"{name} が要求を受け付けませんでした（{status}）。モデル・Thinking・検索・入力の長さを確認してください。")


def _error_detail(response):
    # A generic 400, for instance, is not evidence of a context overflow.
    if response.status not in (400, 403, 404, 422):
        return None
    try:
        body = json.loads(response.read(16384))
        return body.get("error") if isinstance(body, dict) else None
    except (ValueError, OSError, HTTPException, RecursionError):
        return None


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
def request(mode, token, method, path, body=None, stop=None):
    name = LABELS[mode]
    if not path.startswith("/") or path.startswith("//") or method not in ("GET", "POST"):
        raise ValueError("API の要求先が正しくありません。")
    if stop is not None and stop.is_set():
        raise Stopped()
    secret = token()
    if not secret or not secret.isascii() or not secret.isprintable():
        raise vendor_error(mode, 401)
    conn = HTTPSConnection(HOSTS[mode], timeout=15)
    finished = threading.Event()
    sending = False
    refused = False
    try:
        conn.connect()
        if stop is not None:
            if stop.is_set():
                raise Stopped()
            conn.sock.settimeout(120)
            threading.Thread(target=_watch, args=(conn.sock,stop,finished), daemon=True).start()
        if mode == "claude":
            headers = {"x-api-key": secret, "anthropic-version": "2023-06-01"}
        else:
            headers = {"Authorization": "Bearer " + secret}
        if body is None:
            conn.request(method, path, headers=headers)
        else:
            headers.update({"Content-Type": "application/json", "Accept": "text/event-stream"})
            encoded = json.dumps(body,ensure_ascii=False).encode()
            sending = True
            conn.request(method, path, encoded, headers)
        # http.client never follows redirects, even for credential-bearing GETs.
        with conn.getresponse() as response:
            if response.status != 200:
                raise vendor_error(mode, response.status, _error_detail(response), inference=sending)
            yield response
    except AIError as exc:
        # A simultaneous cancellation must not hide an observed refusal.
        refused = exc.code == "policy_blocked"
        raise
    except (OSError, HTTPException):
        raise AIError("network", f"{name} との通信が中断しました。接続の回復後に再試行してください。",
                      uncertain=sending) from None
    except (json.JSONDecodeError, UnicodeError, TypeError, KeyError, AttributeError):
        raise AIError("protocol", f"{name} の応答形式を確認できません。", uncertain=sending) from None
    finally:
        finished.set()
        conn.close()
        if not refused and stop is not None and stop.is_set():
            raise Stopped()


def events(response, stop):
    data = []
    for line in response:
        if stop is not None and stop.is_set():
            raise Stopped()
        if line.startswith(b"data:"):
            data.append(line[5:].lstrip())
        elif not line.strip() and data:
            payload = b"".join(data).strip()
            data.clear()
            if payload == b"[DONE]":
                return
            yield json.loads(payload)


def structured(answer, schema):
    try:
        data = json.loads(answer)
        jsonschema.Draft202012Validator(schema).validate(data)
        return data
    except (ValueError, jsonschema.ValidationError):
        raise AIError("protocol", "AI の構造化出力を読み取れません。再試行してください。") from None
