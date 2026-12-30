"""Local send review. Never store a second copy of prompts, images or credentials."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import tempfile

from ai_errors import AIError
from storage import _upload, _child


def digest(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def rejected(message):
    code = (message.get("failure") or {}).get("code")
    return code == "policy_blocked" or (
        code == "invalid_prompt" and "利用ポリシー" in message.get("error", ""))


def safe_messages(topic):
    messages = topic["messages"]
    return [m for i, m in enumerate(messages)
            if not rejected(m) and not (m["role"] == "user" and i+1 < len(messages)
                                        and (rejected(messages[i+1]) or messages[i+1]["status"] == "running"))]


def protected(book):
    return bool(book.get("blockedInputs")) or any(
        rejected(m) for t in book["topics"] for m in t["messages"])


def refuse_repeat():
    raise AIError("policy_blocked", "以前に拒否された入力です。再送を停止しました。"
                  "送信内容とサービスの利用ポリシーを確認してください。")


class ReviewRequired(Exception):
    def __init__(self, review):
        self.review = review


def check_review(data, review, required):
    if data.get("reviewToken"):
        if data["reviewToken"] != review["token"]:
            raise ValueError("確認後に送信内容や接続先が変わりました。もう一度確認してください。")
    elif required:
        raise ReviewRequired(review)


class Staged:
    """New attachments stay out of the library until the final send is accepted."""
    def __init__(self, store, folder, files):
        self.store, self.folder = store, folder
        self.files = [_upload(folder, f) for f in files]
        self.ids = {f["id"] for f in self.files}

    def read_file(self, bid, file):
        if file["id"] in self.ids:
            return self.store.read_attachment(self.folder, file)
        return self.store.read_file(bid, file)

    def commit(self, bid, images):
        if not self.files:
            return images
        destination = _child(self.store._folder(bid), "attachments")
        for path in self.folder.iterdir():
            path.rename(_child(destination, path.name))
        return [destination / p.name if p.parent == self.folder else p for p in images]


@contextmanager
def stage(store, bid, files):
    if not isinstance(files, list):
        raise ValueError("添付ファイルの一覧が不正です。")
    if not files:
        yield Staged(store, None, [])
        return
    # Same volume for atomic rename. Do not create a permanent attachment on preview.
    with tempfile.TemporaryDirectory(dir=store._folder(bid)) as temp:
        yield Staged(store, Path(temp), files)


def evidence(answer, documents):
    """Match only short literal quotes. A match is not proof of interpretation."""
    if not documents:
        return []
    results = []
    for number, quote in re.findall(r"【資料([1-9][0-9]{0,2})「([^」\n]{4,100})」】", answer)[:8]:
        index = int(number) - 1
        if index >= len(documents):
            continue
        name, text = documents[index]
        start = text.find(quote)
        if start >= 0:
            results.append(dict(name=name, number=index+1, quote=quote, offset=start+1,
                                excerpt=text[max(0, start-50):start+len(quote)+50]))
    return results
