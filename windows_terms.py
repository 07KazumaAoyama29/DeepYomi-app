"""First-run consent for the Microsoft code in the packaged Windows interpreter."""
import hashlib
from pathlib import Path
import tempfile


TITLE = "DeepYomi — Windows 版の追加条件"
TERMS = (
    "同梱の Python に含まれる Microsoft のコードに、次の条件が適用されます。\n"
    "DeepYomi 本体は MIT ライセンスです。\n\n"
    "・Microsoft の著作権、商標、特許の表示を変更しないでください。\n"
    "・製品名に Microsoft の商標を使ったり、Microsoft が提供・推奨する製品と"
    "誤解させたりしないでください。\n"
    "・当該コードを Microsoft 以外の OS・ランタイム・アプリケーション基盤で"
    "動作させるために配布したり、有害・欺瞞的・違法なプログラムに含めたりしないでください。\n"
    "・再配布する場合は、配布者および外部の利用者にも Microsoft の要件と同等以上に"
    "当該コードを保護する条件への同意を求めてください。\n\n"
    "原文は展開先の licenses\\Python.txt にある\n"
    "「Additional Conditions for this Windows binary build」です。\n\n"
    "この追加条件に同意して DeepYomi を起動しますか？\n"
    "「いいえ」を選ぶと終了します。同意の記録はこの PC にのみ保存します。"
)
MARKER = "windows-terms.txt"


def _ask():
    import ctypes
    # Yes/No, information icon, default No, foreground.
    return ctypes.windll.user32.MessageBoxW(None, TERMS, TITLE, 0x04 | 0x40 | 0x100 | 0x10000) == 6


def accept(home: Path, app: Path) -> bool:
    try:
        license_text = (app / "licenses" / "Python.txt").read_bytes()
    except OSError:
        return False
    if b"Additional Conditions for this Windows binary build" not in license_text:
        return False
    version = hashlib.sha256(TERMS.encode("utf-8") + b"\0" + license_text).hexdigest()
    record = home / MARKER
    try:
        if record.read_bytes() == version.encode("ascii"):
            return True
    except OSError:
        pass
    if not _ask():
        return False
    try:
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=home, delete=False) as tmp:
            tmp.write(version.encode("ascii"))
        Path(tmp.name).replace(record)
    except OSError:
        print("同意の記録を保存できませんでした。次回起動時にもう一度確認します。")
    return True
