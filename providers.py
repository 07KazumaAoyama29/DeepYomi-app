"""Local connection selection. Never retry a request via another billing route."""
from pathlib import Path
from functools import partial

from ai_contract import AIClient
from codex_bridge import Codex
from storage import _load_json, _write_json


API_NAMES = {"api": "OpenAI API", "claude": "Claude API"}
# Keep rejecting keys for removed services before sending them to another vendor.
KEY_PREFIXES = {"api": ("sk-proj-", "sk-svcacct-"), "unsupported": ("AIza", "AQ."), "claude": ("sk-ant-",)}


class Providers:
    MODES = ("chatgpt", "codex", *API_NAMES)

    def __init__(self, home: Path, *, codex=Codex, oauth=None, responses=None):
        self.home = home
        self.path = home / "provider.json"
        self._codex = codex
        self._oauth = oauth
        self._responses = responses
        self._keys: dict[str, str] = {}
        self._clients: dict[str, AIClient] = {}
        self.mode = "chatgpt"
        if self.path.exists():
            try:
                mode = _load_json(self.path)["provider"]
                if mode not in self.MODES:
                    raise ValueError
                self.mode = mode
            except (ValueError, KeyError, OSError, TypeError):
                # Removed or unreadable selections must not activate another account.
                self.mode = "unavailable"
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
        if self.mode in API_NAMES:
            return f"{API_NAMES[self.mode]} 接続中。利用量や契約に応じて料金が発生します。"
        return "ChatGPT プランを使用中です。"

    def connection(self):
        state = dict(connected=False, pending=False, error="", account="", persistent=False)
        if self.mode == "codex":
            state.update(connected=bool(self.models), persistent=True)
        elif self.mode in API_NAMES:
            state.update(connected=self.mode in self._keys)
        elif self.mode == "unavailable":
            state["error"] = "以前の接続先は利用できません。接続先を選択してください。"
        else:
            try:
                state.update(self._login().status())
                if not state["connected"]:
                    self._clients.pop("chatgpt", None)
            except (ImportError, OSError, ValueError):
                state["error"] = "認証設定を読み込めません。セットアップ状況と設定フォルダを確認してください。"
        return state

    def ask(self, prompt, **options):
        if not self.models:
            raise ValueError(self.notice)
        return self._clients[self.mode].ask(prompt, **options)

    def _api_key(self, mode):
        if mode != self.mode or mode not in self._keys:
            raise ValueError("API キーを再入力してください。")
        return self._keys[mode]

    def _refresh(self):
        # Bind each callback to one vendor. A retained client cannot read
        # another vendor's key after switching the connection.
        token = partial(self._api_key, self.mode) if self.mode in API_NAMES else self._login().token
        if self.mode == "claude":
            from claude_ai import ClaudeAI
            client = ClaudeAI(token)
        else:
            if self._responses is None:
                from responses_ai import ResponsesAI
                self._responses = ResponsesAI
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
        elif mode == "chatgpt" and action == "cancel":
            self._login().cancel()
        elif mode in API_NAMES and action == "connect":
            key = request.get("key")
            if (not isinstance(key, str) or not 1 <= len(key) <= 4096 or
                    not key.isascii() or not key.isprintable() or " " in key):
                raise ValueError("API キーを確認してください。")
            if any(other != mode and key.startswith(prefixes) for other, prefixes in KEY_PREFIXES.items()):
                raise ValueError("別の接続先のキーのようです。送信せずに中止しました。")
            self._clients.pop(mode, None)
            self._keys[mode] = key
            try:
                self._refresh()
            except Exception:
                self._keys.pop(mode, None)
                raise
        elif mode != "codex" and action == "logout":
            self._clients.pop(mode, None)
            if mode in API_NAMES:
                self._keys.pop(mode, None)
            else:
                self._login().logout()
        elif mode != "codex" and action == "refresh":
            self._clients.pop(mode, None)
            self._refresh()
        else:
            raise ValueError("接続操作を確認してください。")
