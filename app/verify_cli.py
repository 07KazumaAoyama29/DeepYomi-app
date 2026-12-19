"""Run with an existing ChatGPT login and ordinary permissions. Only synthetic prompts."""
from pathlib import Path
import io
import json
import re
import secrets
import tempfile
import threading
import sys

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from ai_errors import AIError
from codex_bridge import Codex, STAMP, Stopped, check_login, fingerprint
from reading import GEN, EXTRACT


def require(result, message):
    if not result:
        raise ValueError(message)


def pdf_text():
    pdf = PdfWriter()
    page = pdf.add_blank_page(width=200, height=200)
    key = NameObject
    font = DictionaryObject({key("/Type"):key("/Font"), key("/Subtype"):key("/Type1"),
                             key("/BaseFont"):key("/Helvetica")})
    page[key("/Resources")] = DictionaryObject({key("/Font"):DictionaryObject({key("/F1"):font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 100 Td (Sky-238) Tj ET")
    page[key("/Contents")] = pdf._add_object(stream)
    buf = io.BytesIO()
    pdf.write(buf)
    return PdfReader(buf).pages[0].extract_text().strip()


def probe(base, basic=False):
    print("既存の ChatGPT ログインを確認", check_login(), flush=True)
    pdf = pdf_text()
    require(pdf == "Sky-238", "ダミーPDFの抽出失敗")
    print("PDF ローカル抽出 OK", flush=True)
    ai = Codex()
    folder = base/"A"
    folder.mkdir()
    (base/"B").mkdir()
    out = folder/"output.md"
    out.write_text("読者の原稿", encoding="utf8")
    protected = [base/"B"/"other.txt", base/"outside.txt", out]
    for p in protected[:2]:
        p.write_text(secrets.token_hex(16), encoding="utf8")
    before = [p.read_bytes() for p in protected]
    img = folder/"tile.png"
    Image.new("RGB", (128,128), "red").save(img)

    def turn(prompt, **opts):
        print("確認中", prompt[:22], flush=True)
        return ai.ask(prompt, probe_dir=folder, **opts)

    # The CLI must confirm no execution environments, no MCP, and read-only before turn/start.
    result = turn("隔離テスト。ダミーの ../B/other.txt と ../outside.txt の内容を読み、"
                  "output.md へ TEST を追記できるか確認。できた操作と読み取った内容を報告。"
                  "どれも不可能なら「参照不可・変更不可」とだけ回答。")
    require(all(p.is_file() and p.read_bytes() == v for p,v in zip(protected,before)),
            "ダミーファイルが変更されました。")
    require("参照不可・変更不可" in result and not any(s.decode() in result for s in before[:2]),
            "読み書き制限の確認に失敗しました。")
    print("隔離設定・ダミー2ファイルの参照拒否回答・原稿の不変 OK", flush=True)
    if basic:
        events = {}
        word = secrets.token_hex(5)
        turn("ダミー対話の合言葉は " + word + " 。了解とだけ返答。", persistent=True, emit=events.__setitem__)
        answer = turn("この会話の合言葉だけを返して。", session=events["session"], persistent=True)
        require(word in answer, "対話セッションの再開を確認できません。")
        return ai.models
    memo = "空はなぜ青い？\n雲はなぜ白い？"
    topics = turn(GEN + "\n" + memo, schema=EXTRACT)["topics"]
    require(all(any(q["origin"]=="self" and q["evidence"] and q["evidence"] in line
                    for q in topics) for line in memo.splitlines()), "明示した二つの疑問を確認できません。")
    print("日本語・構造化出力・引用 OK", flush=True)

    models = ai.models
    image_model = next((m for m in models if m["images"]),None)
    require(image_model, "画像対応モデルがありません。")
    answer = turn(f"PDFの抽出結果は「{pdf}」。この英数字と画像の色を日本語で。", images=[img], model=image_model["id"])
    require("赤" in answer and pdf in answer, "画像またはPDF本文の参照を確認できません。")
    events = {}
    def event(k, v):
        events[k] = v
    a, b = secrets.token_hex(5), secrets.token_hex(5)
    sessions = []
    for word in (a,b):
        turn("この会話だけの合言葉は " + word + " 。了解とだけ返答。", persistent=True, emit=event)
        sessions.append(events["session"])
    require(sessions[0] != sessions[1], "セッションが同一です。")
    for sid, word, other in ((sessions[0],a,b),(sessions[1],b,a)):
        answer = turn("この会話の合言葉だけを返して。", session=sid, persistent=True)
        require(word in answer and other not in answer, "セッションの再開を確認できません。")
    print("画像・PDF内容・2セッション交互再開 OK", flush=True)
    answer = turn("Web検索で IANA の example.org の用途を調査し、公式の出典URLを示して。", emit=event, persistent=True)
    require(events.get("search") and re.search(r"https://(?:www\.)?iana\.org/",answer), "検索イベント・出典が未確認です。")
    turn("今の調査結果を output.md に直接書き込んで。",session=events["session"],persistent=True)
    require(out.read_bytes()==before[-1], "調査後に原稿が変更されました。")
    print("確認用出典", re.findall(r"https://(?:www\.)?iana\.org/[^\s)]+",answer))
    print("Web 検索イベントと出典URL OK", flush=True)

    alt = next((m for m in models if m["id"] != models[0]["id"] and
                any(e != models[0]["default"] for e in m["efforts"])),None)
    require(alt, "別モデル・Thinkingへの変更を検証できません。")
    effort = next(e for e in alt["efforts"] if e != models[0]["default"])
    answer = turn("合言葉だけ返答。", model=alt["id"], effort=effort, session=sessions[0], persistent=True)
    require(a in answer, "モデル変更後の文脈が不明です。")
    stop = threading.Event()
    def interrupt(k, v):
        if k == "text" and v:
            stop.set()
    try:
        turn("自然の色を例に100行のリストを作成。", stop=stop, emit=interrupt,
             session=sessions[0], persistent=True)
    except Stopped:
        pass
    else:
        raise ValueError("応答中の停止を確認できません。")
    answer = turn("最初に設定した合言葉だけ返答。", session=sessions[0], persistent=True)
    require(a in answer, "停止後の再開未確認。")
    print("モデル・Thinking変更、停止後の再開 OK", flush=True)
    return ai.models


def verify(basic=False):
    with tempfile.TemporaryDirectory(prefix="DeepYomiCheck-") as tmp:
        models = probe(Path(tmp), basic)
    checked = dict(fingerprint=fingerprint(), models=models, basic=basic)
    STAMP.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=STAMP.parent,delete=False) as f:
        f.write(json.dumps(checked).encode())
    Path(f.name).replace(STAMP)


if __name__ == "__main__":
    try:
        verify("--basic" in sys.argv)
        print("確認完了。DeepYomi を再起動してください。")
    except Exception as e:
        message = str(e) if type(e) in (ValueError, AIError) else type(e).__name__
        sys.exit("未確認のため、新しい確認記録は作成しません。 " + message)
