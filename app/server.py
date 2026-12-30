"""Loopback-only HTTP frontend for a single local user."""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler
from loopback import ThreadingLoopbackServer
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

from ai_errors import AIError
from app_paths import CONFIG_DIR
from desktop_browser import open_url
from reading import ReadingLab
from storage import Store

STATIC = Path(__file__).with_name("static")
MIME = {".css": "text/css", ".js": "text/javascript", ".html": "text/html"}
MAX_BODY = 80 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_bytes(self, code, data, mime):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "base-uri 'none'; object-src 'none'; form-action 'self'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:")
        self.end_headers()
        self.wfile.write(data)

    def json(self, status, obj):
        self.send_bytes(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def allowed(self):
        host = f"127.0.0.1:{self.server.server_port}"
        return (self.headers.get("Host") == host and
                self.headers.get("Origin", "http://" + host) == "http://" + host and
                self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin"))

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        route = urlsplit(self.path).path
        if route == "/":
            route = "/index.html"
        if re.fullmatch(r"/cover/[a-f0-9]{32}", route):
            try:
                with self.server.lab.lock:
                    return self.send_bytes(200, *self.server.lab.store.cover(route[7:]))
            except (OSError, ValueError):
                return self.send_error(404)
        if re.fullmatch(r"/[a-zA-Z0-9_-]+\.(html|css|js)", route):
            file = STATIC / route[1:]
            if file.is_file() and not file.is_symlink():
                return self.send_bytes(200, file.read_bytes(), MIME[file.suffix] + "; charset=utf-8")
        self.send_error(404)

    def do_POST(self):
        if (not self.allowed() or self.headers.get("X-ReadingLab") != "1"
                or self.headers.get_content_type() != "application/json"
                or not re.fullmatch("/api/[a-zA-Z]+", self.path)):
            return self.json(403, dict(error="この接続は許可されていません。"))
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= MAX_BODY:
                return self.json(413, dict(error="送信量を減らしてください。添付は一度に合計約 55 MiB までです。"))
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise TypeError
            action = self.path[5:]
            # A preview.2/.3 tab left open across a restart can address the same
            # book IDs in a restored copy. Only status may bootstrap a browser.
            browser = "Origin" in self.headers or "Sec-Fetch-Site" in self.headers
            if browser and action in ("send", "generate", "suggest", "analyzeReflection"):
                payload["reviewBeforeSend"] = True
            if browser and action != "status" and "expectedLibrary" not in payload:
                raise ValueError("旧版の画面です。編集中の文章を退避し、画面を再読み込みしてください。")
            result = self.server.lab.dispatch(action, payload)
        except (KeyError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError):
            return self.json(400, dict(error="入力または応答の形式を確認してください。"))
        except AIError as exc:
            return self.json(400, dict(error=str(exc), failure=exc.details()))
        except ValueError as exc:
            return self.json(400, dict(error=str(exc)))
        except OSError:
            return self.json(500, dict(error="読み書きに失敗しました。保存先・空き容量を確認し、再試行してください。"))
        except Exception:
            return self.json(500, dict(error="処理に失敗しました。入力と CLI の動作を確認してください。"))
        self.json(200, result)


def create_server(lab, port=8766):
    server = ThreadingLoopbackServer(port, Handler)
    server.lab = lab
    return server


def shutdown_lab(lab):
    lab.shutdown()
    until = time.monotonic() + 4
    while lab.jobs and time.monotonic() < until:
        time.sleep(.1)


def is_mac_app():
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return False
    folder = Path(sys.executable).parent
    return (folder.name == "MacOS" and folder.parent.name == "Contents"
            and folder.parent.parent.suffix == ".app")


def launch_mac_app(home, port, testing):
    import mac_app
    message = "起動に失敗しました。DeepYomi を終了してから、もう一度開いてください。"
    try:
        # AppKit's terminate: may exit the process without unwinding Python.
        # The application delegate also closes this stack before terminating.
        with ExitStack() as stack:
            if testing:
                home = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="DeepYomi-app-")))
            lab = ReadingLab(Store(home / "location.json"))
            stack.callback(shutdown_lab, lab)
            try:
                server = stack.enter_context(create_server(lab, port))
            except OSError:
                message = (f"127.0.0.1:{port} を使用できません。すでに起動中の場合は、"
                           "Dock の DeepYomi アイコンから読書画面を開けます。")
                raise
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            stack.callback(worker.join)
            stack.callback(server.shutdown)
            mac_app.run(f"http://127.0.0.1:{port}/", stack.close, testing)
    except Exception:
        if testing:
            raise
        mac_app.alert("DeepYomi を起動できません", message)
        raise SystemExit(1) from None


def main():
    parser = argparse.ArgumentParser(description="DeepYomi")
    parser.add_argument("--no-browser", action="store_true", help="ブラウザを自動で開かない")
    parser.add_argument("--self-test", action="store_true", help="外部送信なしで配布物を確認")
    parser.add_argument("--test-port", type=int, help="配布検証専用の別ポートと専用設定で起動")
    parser.add_argument("--test-app", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("command", nargs="?", choices=["chat", "verify"], help="Codex CLI 接続テスト（利用枠を消費）")
    args = parser.parse_args()
    port, home = 8766, CONFIG_DIR
    if args.test_port is not None:
        if args.command or args.self_test or not 1024 <= args.test_port <= 65535 or args.test_port == port:
            parser.error("配布検証には通常起動と異なるポート（1024〜65535）を単独で指定してください。")
        port = args.test_port
        home = CONFIG_DIR / f"test-{port}"
    if args.test_app and (not is_mac_app() or args.test_port is None or args.no_browser):
        parser.error("--test-app は Mac アプリと --test-port を組み合わせて使用してください。")
    if os.name == "posix":
        os.umask(0o077)
    if getattr(sys, "frozen", False):
        import ssl
        if not ssl.get_default_verify_paths().cafile and not ssl.get_default_verify_paths().capath:
            import certifi
            os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    if args.self_test:
        from bundle_check import check
        check()
        return
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        from windows_terms import accept
        if not accept(home, Path(sys.executable).parent):
            sys.exit("Windows 版の追加条件への同意を確認できなかったため、終了します。")
    if args.command:
        from verify_cli import verify
        try:
            verify(basic=args.command == "chat")
        except Exception as exc:
            sys.exit(str(exc) if type(exc) in (ValueError, AIError) else "Codex CLI の確認に失敗しました。")
        print("確認完了。DeepYomi を再起動してください。")
        return
    if is_mac_app() and not args.no_browser:
        return launch_mac_app(home, port, args.test_app)
    lab = ReadingLab(Store(home / "location.json"))
    try:
        server = create_server(lab, port)
    except OSError:
        sys.exit(f"127.0.0.1:{port} を使用できません。既に起動中か確認してください。")
    url = f"http://127.0.0.1:{port}/"
    print(f"DeepYomi  {url}   終了は Ctrl+C", flush=True)
    with server:
        if not args.no_browser:
            threading.Thread(target=open_url, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            shutdown_lab(lab)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
