"""Gemini Developer API. Local history is supplied in each generateContent prompt."""
import base64
import json
from pathlib import Path
import re
import threading
from urllib.parse import urlencode

from ai_contract import RESELECT, Stopped
from vendor_http import events, request, structured


POLICY = Path(__file__).with_name("AGENTS.md")
NO_SEARCH = "この接続では Web 検索はできません。検索やリンク先の確認を行ったとは述べず、外部未確認の情報は区別してください。"
MIME = {".png":"image/png", ".jpg":"image/jpeg", ".jpeg":"image/jpeg", ".webp":"image/webp"}
BAD_STREAM = "Gemini の回答が完了しませんでした。接続や利用上限を確認してください。"
TEXT_MODEL = re.compile(
    r"models/(gemini-(?:(?:2\.5|[34](?:\.\d+)?)-(?:flash(?:-lite)?|pro|carbon|neon|hydrogen)"
    r"(?:-preview)?(?:-\d{2,4})*|(?:flash(?:-lite)?|pro)-latest))")


def _model(item):
    if "generateContent" not in item.get("supportedGenerationMethods", []):
        return None
    match = TEXT_MODEL.fullmatch(item.get("name", ""))
    if not match:
        return None
    slug = match[1]
    levels = ["auto"]
    if item.get("thinking") is not False:
        if slug.startswith(("gemini-3", "gemini-4")):
            levels.extend(["low", "medium", "high"])
            if slug.startswith("gemini-3-pro"):
                levels.remove("medium")
            elif slug.startswith(("gemini-4-neon", "gemini-4-hydrogen")):
                levels.append("xhigh")
            elif slug.startswith(("gemini-3-flash", "gemini-3.1-flash-lite",
                                  "gemini-3.5-flash-lite", "gemini-3.6-flash")):
                levels.insert(1, "minimal")
        elif slug.startswith("gemini-2.5-"):
            levels.extend(["low", "medium", "high"])
    return dict(id=slug, name=item.get("displayName") or slug, default="auto", efforts=levels,
                images=True, search=False)


def _stream(response, emit, stop):
    text = ""
    sources = []
    for event in events(response, stop):
        if "error" in event:
            raise ValueError(BAD_STREAM)
        if event.get("promptFeedback", {}).get("blockReason"):
            raise ValueError("Gemini が入力を受け付けませんでした。内容を確認してください。")
        for candidate in event.get("candidates", []):
            if candidate.get("index", 0) != 0:
                continue
            finish = candidate.get("finishReason")
            if finish and finish not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
                raise ValueError("Gemini の回答が途中で終了しました。内容や出力の長さを確認してください。")
            for part in candidate.get("content", {}).get("parts", []):
                if not part.get("thought") and part.get("text"):
                    text += part["text"]
                    emit("text", text)
            for source in candidate.get("citationMetadata", {}).get("citationSources", []):
                uri = source.get("uri", "")
                if re.fullmatch(r"https?://[^<>\s\\]+", uri) and uri not in sources:
                    sources.append(uri)
            if finish == "STOP" and text.strip():
                return text, sources
    raise ValueError(BAD_STREAM)


class GeminiAI:
    notice = "Gemini API の接続を確認してください。"

    def __init__(self, token):
        self.token = token
        self.models = []

    def refresh(self):
        self.models = []
        catalog = {}
        params = dict(pageSize=1000)
        seen = set()
        while True:
            with request("gemini", self.token, "GET", "/v1beta/models?" + urlencode(params)) as response:
                page = json.load(response)
                for item in page.get("models", []):
                    if model := _model(item):
                        catalog[model["id"]] = model
                token = page.get("nextPageToken")
                if not token:
                    break
                if token in seen or len(seen) >= 20:
                    raise ValueError("Gemini のモデル一覧を最後まで取得できませんでした。")
                params["pageToken"] = token
                seen.add(token)
        if not catalog:
            raise ValueError("利用できる Gemini の対話モデルがありません。キーの権限を確認してください。")
        # Prefer stable Flash models, retaining catalog order within each class.
        self.models = sorted(catalog.values(), key=lambda m:
                             ("preview" in m["id"], "latest" in m["id"], "flash" not in m["id"]))
        self.notice = "Gemini API 接続中。Web 検索は利用できません。"
        return self.models

    def ask(self, prompt, *, model="", effort="", session=None, images=(), schema=None,
            stop=None, emit=lambda *_: None, persistent=False):
        stop = stop or threading.Event()
        if stop.is_set():
            raise Stopped()
        choice = next((m for m in self.models if not model or m["id"] == model), None)
        if not choice or effort and effort not in choice["efforts"]:
            raise ValueError(RESELECT)
        slug = choice["id"]
        config = {}
        if effort and effort != "auto":
            if slug.startswith("gemini-2.5-"):
                config["thinkingConfig"] = dict(thinkingBudget={"low":1024, "medium":4096, "high":8192}[effort])
            else:
                config["thinkingConfig"] = dict(thinkingLevel=effort.upper())
        if schema:
            config.update(responseMimeType="application/json", responseJsonSchema=schema)
        parts = [dict(text=prompt)]
        for path in images:
            mime = MIME.get(path.suffix.lower())
            if not mime:
                raise ValueError("画像形式を確認してください。")
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            parts.append(dict(inlineData=dict(mimeType=mime, data=data)))
        # Grounded results have separate display and retention requirements.
        # Never request Google Search in DeepYomi's replayable, exportable history.
        policy = POLICY.read_text(encoding="utf8") + "\n" + NO_SEARCH
        body = dict(contents=[dict(role="user", parts=parts)],
                    systemInstruction=dict(parts=[dict(text=policy)]), generationConfig=config)
        if images and len(json.dumps(body, ensure_ascii=False).encode()) > 20_000_000:
            raise ValueError("Gemini の画像込み送信量が 20 MB を超えます。画像を減らしてください。")
        route = f"/v1beta/models/{slug}:streamGenerateContent?alt=sse"
        with request("gemini", self.token, "POST", route, body=body, stop=stop) as response:
            answer, sources = _stream(response, emit, stop)
        if schema:
            return structured(answer, schema)
        emit("search", False)
        if sources:
            answer += "\n\n" + " ".join(f"[引用元](<{url}>)" for url in sources)
        question = prompt.rsplit("今回の発言\n", 1)[-1]
        if re.search(r"検索|調査|調べて|出典|裏付け|ファクトチェック|ウェブ|web\b|search\b|最新情報", question, re.I):
            answer += "\n\n※ DeepYomi の Gemini 接続では Web 検索を実行していません。"
        return answer
