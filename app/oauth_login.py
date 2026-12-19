"""Sign in with ChatGPT for locally hosted OSS clients (one active account).

https://developers.openai.com/siwc/token-sharing-open-source
The browser sees the authorization request and callback, never the token set.
"""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler
from loopback import LoopbackServer
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
import uuid
from desktop_browser import open_url
from ai_errors import AIError


ISSUER = "https://auth.openai.com"
TOKEN = ISSUER + "/api/accounts/oauth/token"
RESOURCE = "https://api.openai.com/v1"
PLAN = "chatgpt.tokens.use.direct"
NEW = "dynamic_agent_client"
CALLBACK = "/auth/callback"
EXPIRED = {"invalid_grant", "invalid_refresh_token", "token_expired",
           "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused"}
NO_PLAN = "ChatGPTプランの利用が許可されていません。設定から再度認可してください。"
SAVE_WARNING = "更新後の認証情報を保存できません。次回の利用時に保存を再試行します。再起動後は再ログインが必要な場合があります。"


class _Failure(Exception):
    """Only fixed, user-safe messages may cross the server boundary."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request(url, form=None):
    if not url.startswith(ISSUER + "/"):
        raise _Failure("認証先を確認できませんでした。")
    data = urlencode(form).encode() if form is not None else None
    with build_opener(_NoRedirect).open(Request(url, data=data), timeout=10) as response:
        raw = response.read(1024 * 1024)
        return json.loads(raw) if raw else None


def _verify(value, client, nonce):
    import jwt
    kid = jwt.get_unverified_header(value)["kid"]
    keys = _request(ISSUER + "/.well-known/jwks.json")["keys"]
    jwk = next(k for k in keys if k["kid"] == kid and k.get("use", "sig") == "sig")
    key = jwt.PyJWK.from_dict(jwk, algorithm="RS256").key
    claims = jwt.decode(value, key, algorithms=["RS256"], issuer=ISSUER, audience=client,
                        options={"require": ["sub", "nonce", "exp", "iss", "aud"]})
    if claims["nonce"] != nonce or not claims["sub"] or claims.get("azp", client) != client:
        raise _Failure("ChatGPTの本人確認に失敗しました。")
    return claims


def _cipher(host, create):
    # Large OAuth records exceed the per-item limit in Windows Credential Manager.
    # Keep a small encryption key in the OS vault and only ciphertext on disk.
    try:
        import keyring
        from cryptography.fernet import Fernet
        vault = keyring.get_keyring()
        if type(vault).__module__ not in {"keyring.backends.Windows", "keyring.backends.macOS",
                                         "keyring.backends.SecretService", "keyring.backends.kwallet"}:
            return None
        service = "DeepYomi.ChatGPT"
        key = vault.get_password(service, host)
        if not key and create:
            key = Fernet.generate_key().decode()
            vault.set_password(service, host, key)
        return Fernet(key.encode()) if key else None
    except Exception:
        return None


class _Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Never log authorization URLs.

    def setup(self):
        self.request.settimeout(2)
        super().setup()

    def do_GET(self):
        path = urlsplit(self.path)
        params = parse_qs(path.query, keep_blank_values=True)
        if (self.headers.get("Host") != self.server.host or path.path != CALLBACK
                or any(len(v) != 1 for v in params.values())
                or params.get("state") != [self.server.state]):
            self.send_error(400)
            return
        self.server.result = {k: v[0] for k, v in params.items()}
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write("このタブを閉じ、DeepYomiで接続結果を確認してください。".encode())


def _authorize(host, client, hint, cancel, consent):
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    nonce = secrets.token_urlsafe()
    with LoopbackServer(0, _Callback) as listener:
        listener.timeout = 0.4
        listener.host = f"127.0.0.1:{listener.server_port}"
        listener.state = secrets.token_urlsafe()
        listener.result = None
        redirect = "http://" + listener.host + CALLBACK
        params = dict(client_id=client or NEW, ext_agent_host_id=host, response_type="code",
                      redirect_uri=redirect, resource=RESOURCE, state=listener.state, nonce=nonce,
                      scope="openid profile email offline_access resource.invoke " + PLAN,
                      code_challenge_method="S256", code_challenge=challenge.decode().rstrip("="))
        if not client:
            params["agent_name_hint"] = "DeepYomi"
        elif hint:
            params["id_token_hint"] = hint
        if consent:
            params["prompt"] = "consent"
        if cancel.is_set():
            raise _Failure("ログインを中止しました。")
        if not open_url(ISSUER + "/api/accounts/authorize?" + urlencode(params)):
            raise _Failure("ログイン用ブラウザを開けませんでした。")
        deadline = time.monotonic() + 300
        while listener.result is None:
            if cancel.is_set() or time.monotonic() >= deadline:
                raise _Failure("ログインを中止しました。もう一度お試しください。")
            listener.handle_request()
        reply = listener.result
    if cancel.is_set() or "error" in reply or not reply.get("code"):
        raise _Failure("ChatGPTの認可が完了しませんでした。")
    issued = reply.get("client_id", client)
    if not issued or issued == NEW or (client and issued != client):
        raise _Failure("ChatGPTのアプリ登録を確認できませんでした。")
    tokens = _request(TOKEN, dict(grant_type="authorization_code", client_id=issued,
                                 code=reply["code"], code_verifier=verifier,
                                 redirect_uri=redirect, resource=RESOURCE))
    return issued, tokens, _verify(tokens["id_token"], issued, nonce)


def _session(client, response, previous=None):
    result = dict(previous or {})
    if not all(isinstance(response.get(k), str) and response[k].isascii()
               and response[k].isprintable() and response[k].strip() for k in ("access_token", "refresh_token")):
        raise _Failure("ChatGPTの認証情報が不足しています。再度ログインしてください。")
    ttl = int(response["expires_in"])
    if ttl <= 0:
        raise _Failure("ChatGPTの認証期限を確認できません。")
    result.update(client=client, access=response["access_token"], refresh=response["refresh_token"],
                  expires=time.time() + ttl)
    if not previous or "scope" in response:
        result["plan"] = PLAN in response.get("scope", "").split()
    return result


def _revoke(session):
    for delay in (0, 0.5):
        time.sleep(delay)
        try:
            url = _request(ISSUER + "/.well-known/openid-configuration")["revocation_endpoint"]
            _request(url, dict(token=session["refresh"], token_type_hint="refresh_token",
                               client_id=session["client"]))
            return True
        except HTTPError as exc:
            if exc.code < 500:
                break
        except Exception:
            continue
    return False


class OAuthLogin:
    def __init__(self, home: Path):
        self.path = Path(home) / "auth.json"
        self.staged = self.path.with_suffix(".json.pending")
        self._disk_id = None
        self._unsaved = self._vault_locked = False
        self._refresh_failure = None
        self.lock = threading.RLock()
        self.pending = self.session = self.cipher = None
        self.blocked = False
        self.login_count = 0
        self.error = ""
        self.data = dict(host=uuid.uuid4().urn, profiles={}, profile="")
        if self.path.exists():
            self._load()

    def _load(self):
        """Recover a fully written rotation only for its exact predecessor."""
        self._vault_locked = False
        try:
            raw = self.path.read_bytes()
            data = json.loads(raw)
            profiles = data["profiles"]
            if (not isinstance(profiles, dict) or data["profile"] not in ("", *profiles)
                    or not all(isinstance(info["label"], str) and isinstance(info["identity"], str)
                               for info in profiles.values())):
                raise ValueError
            uuid.UUID(data["host"])
            metadata = {k:data[k] for k in ("host", "profiles", "profile")}
            cipher = session = None
            disk_id = hashlib.sha256(raw).hexdigest() if data.get("encrypted") else None
            staged = None
            if disk_id:
                if self.staged.exists():
                    candidate = self.staged.read_bytes()
                    record = json.loads(candidate)
                    if record.get("previous") == disk_id and all(record[k] == v for k, v in metadata.items()):
                        staged, data = candidate, record
                cipher = _cipher(data["host"], False)
                if cipher is None:
                    self._vault_locked = True
                    raise ValueError
                session = json.loads(cipher.decrypt(data["encrypted"].encode()))
                if (session["client"] != data["profile"]
                        or session["identity"] != profiles[session["client"]]["identity"]
                        or not isinstance(session["plan"], bool)
                        or not isinstance(session["expires"], (int, float))
                        or not all(isinstance(session[k], str) and session[k] for k in ("refresh", "access", "account"))):
                    raise ValueError
        except Exception:
            self.blocked = True
            self.error = "ChatGPT登録を読み込めないため、上書きを停止しました。"
            if self._vault_locked:
                self.error += "OSの資格情報保管庫のロックを解除し、「保存先・AI設定」を開き直してください。"
            else:
                self.error += "設定フォルダを確認してください。"
            return
        self.blocked, self.error = False, ""
        self.data, self.session, self.cipher = metadata, session, cipher
        self._disk_id = disk_id
        if staged is not None:
            try:
                os.replace(self.staged, self.path)
                self._disk_id = hashlib.sha256(staged).hexdigest()
            except OSError:
                self._unsaved = True

    def _save(self, *, rotation=False):
        if self.blocked:
            raise ValueError(self.error)
        data = self.data.copy()
        if self.session and self.cipher:
            data["encrypted"] = self.cipher.encrypt(json.dumps(self.session).encode()).decode()
        stage = rotation and self._disk_id is not None and "encrypted" in data
        if stage:
            data["previous"] = self._disk_id
        raw = json.dumps(data).encode()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            if stage:
                os.replace(tmp, self.staged)
                os.replace(self.staged, self.path)
            else:
                os.replace(tmp, self.path)
            self._disk_id = hashlib.sha256(raw).hexdigest() if "encrypted" in data else None
            self._unsaved = False
            if not stage and self.staged.exists():
                self.staged.unlink(missing_ok=True)
        finally:
            tmp.unlink(missing_ok=True)

    def status(self):
        with self.lock:
            if self._vault_locked:
                self._load()
            profiles = [dict(id=key, label=item["label"]) for key, item in self.data["profiles"].items()]
            return dict(connected=bool(self.session and self.session["plan"]),
                        account=self.session["account"] if self.session else "",
                        profile=self.data["profile"], profiles=profiles,
                        persistent=bool(self.session and self.cipher and not self._unsaved), pending=self.pending is not None,
                        blocked=self.blocked,
                        error=self.error or (NO_PLAN if self.session and not self.session["plan"] else
                                             SAVE_WARNING if self._unsaved else ""))

    def start(self, profile=None):
        with self.lock:
            if self.blocked:
                raise ValueError(self.error)
            if self.pending:
                raise ValueError("ログイン処理中です。")
            client = self.data["profile"] if profile is None else profile
            if not isinstance(client, str) or (client and client not in self.data["profiles"]):
                raise ValueError("ChatGPTの登録を選び直してください。")
            if self.session and client != self.session["client"]:
                raise ValueError("別のアカウントを使う前にログアウトしてください。")
            if not self.path.exists():
                self._save()
            self.error = ""
            self.pending = threading.Event()
            threading.Thread(target=self._login, args=(client, self.pending), daemon=True).start()

    def _login(self, client, cancel):
        try:
            session = self.session or {}
            issued, tokens, claims = _authorize(self.data["host"], client, session.get("hint"),
                                               cancel, bool(session and not session["plan"]))
            identity = hashlib.sha256(claims["sub"].encode()).hexdigest()
            profiles = self.data["profiles"]
            if issued in profiles and profiles[issued]["identity"] != identity:
                raise _Failure("前回と異なるアカウントです。登録を選び直してください。")
            fresh = _session(issued, tokens)
            label = profiles[issued]["label"] if issued in profiles else f"ChatGPT {len(profiles)+1}"
            fresh.update(hint=tokens["id_token"], account=claims.get("email") or label, identity=identity)
            cipher = (self.cipher if session else None) or _cipher(self.data["host"], True)
            with self.lock:
                if cancel.is_set():
                    return
                profiles[issued] = dict(label=label, identity=identity)
                self.data["profile"] = issued
                self.session, self.cipher = fresh, cipher
                self.login_count += 1
                try:
                    self._save()
                except OSError:
                    self._unsaved = True
        except Exception as exc:
            with self.lock:
                if not cancel.is_set():
                    self.error = str(exc) if isinstance(exc, _Failure) else "ChatGPTの認証に失敗しました。接続と設定を確認してください。"
        finally:
            with self.lock:
                if self.pending is cancel:
                    self.pending = None

    def token(self):
        # Waiters share the result of an in-flight refresh, including a failed
        # one. A later explicit operation can try again without a background job.
        observed, original = self._refresh_failure, self.session
        with self.lock:
            if self.blocked:
                raise AIError("permission", self.error)
            if self.pending or not self.session:
                raise AIError("auth_required", "設定からChatGPTにログインしてください。")
            if self._unsaved:
                self._persist_session()
            if not self.session["plan"]:
                raise AIError("permission", NO_PLAN)
            # Even a short-lived token just issued for another waiter can be used.
            margin = 60 if original is self.session else 0
            if self.session["expires"] <= time.time() + margin:
                if self._refresh_failure is not None and self._refresh_failure is not observed:
                    raise AIError(*self._refresh_failure)
                try:
                    self._refresh()
                except AIError as exc:
                    self._refresh_failure = (exc.code, str(exc))
                    raise
                self._refresh_failure = None
            if not self.session["plan"]:
                raise AIError("permission", NO_PLAN)
            return self.session["access"]

    def _persist_session(self):
        # Rotation may already have invalidated the previous refresh token.
        # Never discard the new one or repeat the grant because disk I/O failed.
        try:
            self._save(rotation=True)
        except OSError:
            self._unsaved = True

    def _refresh(self):
        session = self.session
        try:
            reply = _request(TOKEN, dict(grant_type="refresh_token", client_id=session["client"],
                                        refresh_token=session["refresh"], resource=RESOURCE))
        except HTTPError as exc:
            try:
                error = json.loads(exc.read(65536))["error"]
                code = error["code"] if isinstance(error, dict) else error
            except Exception:
                code = None
            if exc.code in (400, 401) and isinstance(code, str) and code in EXPIRED:
                self.session = None
                self.error = "ChatGPTに再度ログインしてください。"
                try:
                    self._save()
                except OSError:
                    self.error += " 認証状態を保存できません。設定フォルダを確認してください。"
                raise AIError("auth_required", self.error) from None
            if exc.code == 429:
                raise AIError("rate_limit", "ChatGPT の認証更新が制限されました。時間を置いて再試行してください。") from None
            raise AIError("service", "ChatGPTの認証を更新できませんでした。時間をおいて再試行してください。") from None
        except OSError:
            raise AIError("network", "ChatGPT の認証更新中に通信が中断しました。接続の回復後に再試行してください。") from None
        except Exception:
            raise AIError("protocol", "ChatGPT の認証応答を確認できません。時間を置いて再試行してください。") from None
        try:
            fresh = _session(session["client"], reply, session)
        except (AttributeError, TypeError, KeyError, ValueError, OverflowError, _Failure):
            raise AIError("protocol", "ChatGPT の認証応答を確認できません。時間を置いて再試行してください。") from None
        self.session = fresh
        self._persist_session()

    def cancel(self):
        with self.lock:
            if self.pending:
                self.pending.set()
                self.pending = None

    def logout(self):
        with self.lock:
            if self.blocked:
                raise ValueError(self.error)
            self.cancel()
            session, self.session = self.session, None
            self.error = ""
            if session and not _revoke(session):
                self.error = "端末からログアウトしました。失効を確認できないためChatGPTの設定で接続を解除してください。"
            if self.path.exists():
                self._save()
