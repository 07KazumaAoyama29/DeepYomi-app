"""Local connection selection. Never retry a request via another billing route."""
from pathlib import Path

from ai_contract import AIClient
from codex_bridge import Codex
from storage import _load_json, _write_json


class Providers:
    MODES = ("codex", "chatgpt", "api")

    def __init__(self, home: Path, *, codex=Codex, oauth=None, responses=None):
        self.home = home
        self.path = home / "provider.json"
        self._codex = codex
        self._oauth = oauth
        self._responses = responses
        self._key = None
        self._clients: dict[str, AIClient] = {}
        self.mode = "codex"
        if self.path.exists():
            try:
                mode = _load_json(self.path)["provider"]
                if mode not in self.MODES:
                    raise ValueError
                self.mode = mode
            except (ValueError, KeyError, OSError, TypeError):
                # Do not activate a previously verified CLI after a corrupt selection.
                self.mode = "api"
        if self.mode == "codex":
            self._clients["codex"] = codex()

    def _login(self):
        if self._oauth is None:
            from oauth_login import OAuthLogin
            self._oauth = OAuthLogin(self.home)
        return self._oauth

    @property
    def models(self):
        active = self._clients.get(self.mode)
        return active.models if active else []

    @property
    def notice(self):
        if self.mode == "codex":
            return self._clients["codex"].notice
        if not self.models:
            return "「保存先・AI設定」で接続し、モデル一覧を取得してください。"
        if self.mode == "api":
            return "OpenAI API 接続中。API の利用料が発生します。"
        return "ChatGPT プランを使用中です。"

    def connection(self):
        state = dict(connected=False, pending=False, error="", account="", persistent=False)
        if self.mode == "codex":
            state.update(connected=bool(self.models), persistent=True)
        elif self.mode == "api":
            state.update(connected=bool(self._key))
        else:
            try:
                state.update(self._login().status())
                if not state["connected"]:
                    self._clients.pop("chatgpt", None)
            except (ImportError, OSError, ValueError):
                state["error"] = "認証設定を読み込めません。Setup.cmd と設定フォルダを確認してください。"
        return state

    def ask(self, prompt, **options):
        if not self.models:
            raise ValueError(self.notice)
        return self._clients[self.mode].ask(prompt, **options)

    def _api_key(self):
        if not self._key:
            raise ValueError("API キーを再入力してください。")
        return self._key

    def _refresh(self):
        if self._responses is None:
            from responses_ai import ResponsesAI
            self._responses = ResponsesAI
        token = self._api_key if self.mode == "api" else self._login().token
        client = self._responses(self.mode, token)
        client.refresh()
        if not client.models:
            raise ValueError("利用可能なモデルがありません。")
        self._clients[self.mode] = client

    def change(self, request):
        mode, action = request["provider"], request["action"]
        if mode not in self.MODES:
            raise ValueError("接続先を選択してください。")
        if action == "select":
            if mode == self.mode:
                return
            if self.mode == "chatgpt" and self.connection()["pending"]:
                raise ValueError("先にログインを完了するかキャンセルしてください。")
            if mode == "codex":
                self._clients["codex"] = self._codex()
            self.home.mkdir(parents=True, exist_ok=True)
            _write_json(self.path, {"provider": mode})
            self.mode = mode
            return
        if mode != self.mode:
            raise ValueError("接続先が変わりました。画面を再読み込みしてください。")
        if mode == "codex" and action == "refresh":
            self._clients["codex"] = self._codex()
        elif mode == "chatgpt" and action == "login":
            import jwt  # Verify setup before starting browser authorization.
            from cryptography.fernet import Fernet
            self._login().start(request.get("profile"))
            self._clients.pop(mode, None)
        elif mode == "api" and action == "connect":
            key = request.get("key")
            if (not isinstance(key, str) or not 1 <= len(key) <= 4096 or
                    not key.isascii() or not key.isprintable() or " " in key):
                raise ValueError("API キーを確認してください。")
            self._clients.pop(mode, None)
            self._key = key
            try:
                self._refresh()
            except Exception:
                self._key = None
                raise
        elif mode != "codex" and action == "logout":
            self._clients.pop(mode, None)
            if mode == "api":
                self._key = None
            else:
                self._login().logout()
        elif mode != "codex" and action == "refresh":
            self._clients.pop(mode, None)
            self._refresh()
        else:
            raise ValueError("接続操作を確認してください。")
