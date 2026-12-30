"""Small offline smoke check for both source and packaged launches."""
import json
from pathlib import Path
import sys
import tempfile


def _check_source_process():
    from url_source import _html
    text, _ = _html("https://example.org", None, b"<article>test</article><script>hidden</script>")
    if text != "test":
        raise RuntimeError("HTML extraction failed")


def check():
    import multiprocessing
    child = multiprocessing.get_context("spawn").Process(target=_check_source_process)
    child.start()
    child.join(20)
    if child.is_alive():
        child.kill()
        child.join()
    if child.exitcode != 0:
        raise RuntimeError("Offline URL worker check failed")
    child.close()
    import jwt
    import keyring
    from cryptography.fernet import Fernet
    from claude_ai import ClaudeAI
    from responses_ai import ResponsesAI
    from oauth_login import OAuthLogin
    from storage import Store
    from library_check import inspect_library
    from vendor_http import structured
    from reading import schema, TEXT
    from codex_bridge import POLICY

    # These backends can silently ignore import failures. Check the native
    # bindings explicitly without reading or writing a credential.
    if sys.platform == "darwin":
        from keyring.backends.macOS import api
        print("macOS Keychain bindings loaded")
    elif sys.platform == "linux":
        from keyring.backends.SecretService import secretstorage
        print("Linux Secret Service bindings loaded")
    if sys.platform in ("linux", "darwin"):
        import ssl
        from cryptography.hazmat.backends.openssl.backend import backend
        # Source builds may link a different library from the published wheels.
        print("Python SSL:", ssl.OPENSSL_VERSION)
        print("cryptography SSL:", backend.openssl_version_text())

    root = Path(__file__).resolve().parent
    for file in (POLICY, root / "skills/別の視点/SKILL.md",
                 *(root / "static" / name for name in (
                     "index.html", "style.css", "app.js", "backup.js", "providers.js", "katex.js", "marked.js",
                     "notes.js", "preview.js", "preview.css", "reflection.js", "render.js", "render.css"))):
        if not file.is_file() or not file.stat().st_size:
            raise RuntimeError(f"Missing resource: {file.name}")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        store = Store(folder / "location.json")
        store.configure(str(folder))
        record = store.save_book({"title":"動作確認", "memo":"読書メモ"})
        restored = Store(folder / "location.json").get(record["id"])
        if restored["memo"] != "読書メモ":
            raise RuntimeError("Reading data did not round-trip")
        report = inspect_library(folder)
        if report["healthy"] != 1 or report["issues"]:
            raise RuntimeError("Reading data inspection failed")
        OAuthLogin(folder)
        for factory in (ClaudeAI, lambda token: ResponsesAI("api", token)):
            factory(lambda: "")
        structured(json.dumps({"title":restored["title"]}), schema(title=TEXT))
        Fernet.generate_key()
    print("DeepYomi offline self-test OK")
