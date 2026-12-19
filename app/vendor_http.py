"""HTTPS transport for local API adapters. Never log request data or follow redirects."""
from contextlib import contextmanager
from http.client import HTTPSConnection, HTTPException
import json
import socket
import threading
import time

import jsonschema

from ai_contract import Stopped


HOSTS = {
    "api": "api.openai.com",
    "chatgpt": "api.openai.com",
    "claude": "api.anthropic.com",
}
LABELS = {"api": "OpenAI API", "chatgpt": "ChatGPT", "claude": "Claude API"}


def _http_error(status, mode):
    name = LABELS[mode]
    if status == 401:
        return "ChatGPT に再ログインしてください。" if mode == "chatgpt" else f"{name} キーを確認してください。"
    if status == 429:
        if mode == "chatgpt":
            return "ChatGPT の利用上限に達した可能性があります。「利用状況を管理」でプランとアプリの上限を確認し、時間を置いて再試行してください。"
        return f"{name} の利用上限・残高を確認し、時間を置いて再試行してください。"
    if mode == "chatgpt" and status == 403:
        return "ChatGPT が要求を許可しませんでした（403）。アカウント・利用地域・ワークスペースの制限と連携の権限を確認してください。"
    if status in (400, 403, 404, 422):
        return f"{name} が要求を受け付けませんでした（{status}）。キー・権限・モデル・Thinking・検索・入力の長さを確認してください。"
    return f"{name} に接続できませんでした（{status}）。時間を置いて再試行してください。"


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
        raise ValueError(f"{name} の認証情報を確認してください。")
    conn = HTTPSConnection(HOSTS[mode], timeout=15)
    finished = threading.Event()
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
            conn.request(method, path, json.dumps(body,ensure_ascii=False).encode(), headers)
        # http.client never follows redirects, even for credential-bearing GETs.
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError(_http_error(response.status,mode))
            yield response
    except (OSError, HTTPException, UnicodeError):
        raise ValueError(f"{name} との通信が中断しました。接続を確認してください。") from None
    except (json.JSONDecodeError, TypeError, KeyError, AttributeError):
        raise ValueError(f"{name} の応答形式を確認できません。") from None
    finally:
        finished.set()
        conn.close()
        if stop is not None and stop.is_set():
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
        raise ValueError("AI の構造化出力を読み取れません。再試行してください。") from None
