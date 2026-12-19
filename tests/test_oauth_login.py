"""Offline OAuth tests. Only the disposable loopback callback uses a socket."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPConnection
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa

import oauth_login as auth


class LoginTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.jwk = jwt.algorithms.RSAAlgorithm.to_jwk(cls.key.public_key(), as_dict=True)
        cls.jwk["kid"] = "kid1"

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.cipher = Fernet(Fernet.generate_key())
        self.vault = self.enterContext(patch.object(auth, "_cipher", return_value=self.cipher))
        self.request = self.enterContext(patch.object(auth, "_request", side_effect=self.respond))
        self.browser = self.enterContext(patch.object(auth, "open_url", side_effect=self.browser_reply))
        self.login = auth.OAuthLogin(self.home)
        self.params = {}
        self.grants = []
        self.claims = {}
        self.issued = "oaiapp_example"
        self.callback = {}
        self.plan = True
        self.errors = []

    def browser_reply(self, url):
        self.params = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        redirect = urlsplit(self.params["redirect_uri"])
        if redirect.hostname != "127.0.0.1":
            return False

        def navigate():
            try:
                for state, status in [("wrong", 400), (self.params["state"], 200)]:
                    conn = HTTPConnection("127.0.0.1", redirect.port, timeout=2)
                    params = dict(state=state, code="secretcode", **self.callback)
                    if self.issued:
                        params["client_id"] = self.issued
                    conn.request("GET", redirect.path + "?" + urlencode(params))
                    response = conn.getresponse()
                    response.read()
                    conn.close()
                    if response.status != status:
                        self.errors.append(response.status)
            except Exception as exc:
                self.errors.append(exc)
        threading.Thread(target=navigate, daemon=True).start()
        return True

    def respond(self, url, form=None):
        if url.endswith("jwks.json"):
            return dict(keys=[self.jwk])
        if url.endswith("openid-configuration"):
            return dict(revocation_endpoint=auth.ISSUER + "/revoke")
        if url.endswith("/revoke"):
            return None
        if url != auth.TOKEN:
            raise AssertionError
        self.grants.append(form)
        claims = dict(sub="subject1", email="a@example.org", iss=auth.ISSUER, aud=form["client_id"],
                      exp=int(time.time())+120, nonce=self.params["nonce"]) | self.claims
        token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid":"kid1"})
        return dict(access_token="secretaccess", refresh_token="secretrefresh" + str(len(self.grants)),
                    id_token=token, expires_in=3600, scope=auth.PLAN if self.plan else "openid")

    def run_login(self, profile=None):
        self.login.start(profile)
        deadline = time.monotonic()+4
        while self.login.status()["pending"] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse(self.login.status()["pending"])
        self.assertFalse(self.errors)
        return self.login.status()

    def test_loopback_bind_does_not_require_dns(self):
        with patch("socket.getfqdn", side_effect=AssertionError("unexpected DNS lookup")):
            with auth.LoopbackServer(0, auth._Callback) as server:
                self.assertEqual(server.server_name, "127.0.0.1")
                self.assertGreater(server.server_port, 0)
                self.assertEqual(server.server_address, (server.server_name, server.server_port))

    def test_callback_pkce_and_token_rotation(self):
        status = self.run_login()
        self.assertTrue(status["connected"], status)
        self.assertEqual(self.params["client_id"], auth.NEW)
        self.assertIn(auth.PLAN, self.params["scope"].split())
        initial, = self.grants
        digest = hashlib.sha256(initial["code_verifier"].encode()).digest()
        self.assertEqual(self.params["code_challenge"], base64.urlsafe_b64encode(digest).decode().rstrip("="))
        self.assertEqual(initial["client_id"], self.issued)
        self.assertEqual(initial["redirect_uri"], self.params["redirect_uri"])
        self.assertEqual(self.login.token(), "secretaccess")
        self.assertNotIn("secret", json.dumps(status))
        self.assertNotIn("secret", self.login.path.read_text())
        self.assertNotIn("a@example.org", self.login.path.read_text())
        restored = auth.OAuthLogin(self.home)
        restored.session["expires"] = 1
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda _: restored.token(), range(3)))
        self.assertEqual(len(self.grants), 2)
        self.assertEqual(self.grants[-1]["refresh_token"], "secretrefresh1")
        self.assertNotIn("scope", self.grants[-1])
        self.assertEqual(auth.OAuthLogin(self.home).session["refresh"], "secretrefresh2")
        restored.logout()
        self.assertEqual(self.request.call_args.args[1]["token"], "secretrefresh2")
        self.login = auth.OAuthLogin(self.home)
        self.assertFalse(self.login.status()["connected"])
        self.issued = None
        old = self.params
        self.assertTrue(self.run_login()["connected"])
        self.assertEqual(self.params["client_id"], "oaiapp_example")
        self.assertEqual(self.params["ext_agent_host_id"], old["ext_agent_host_id"])
        self.assertNotIn("agent_name_hint", self.params)
        self.assertNotIn("id_token_hint", self.params)

    def test_refusal_and_missing_or_wrong_client(self):
        self.callback = dict(error="access_denied")
        self.assertFalse(self.run_login()["connected"])
        self.callback = {}
        self.issued = None
        self.assertFalse(self.run_login()["connected"])
        self.assertEqual(self.grants, [])
        self.issued = "oaiapp_one"
        self.assertTrue(self.run_login()["connected"])
        self.login.logout()
        self.issued = "oaiapp_other"
        self.assertFalse(self.run_login()["connected"])
        self.assertEqual(len(self.grants), 1)
        self.assertTrue(self.run_login("")["connected"])
        self.assertEqual(len(self.login.status()["profiles"]), 2)

    def test_reject_bad_identity_and_keep_active_profile(self):
        for claim in (dict(aud="wrong"), dict(nonce="wrong"), dict(iss="wrong"), dict(exp=0)):
            self.claims = claim
            self.assertFalse(self.run_login()["connected"])
        self.claims = {}
        self.assertTrue(self.run_login()["connected"])
        prior = self.login.session.copy()
        self.claims["sub"] = "someone_else"
        self.assertTrue(self.run_login()["error"])
        self.assertEqual(self.login.session, prior)

    def test_no_plan_and_memory_only(self):
        self.vault.return_value = None
        self.plan = False
        self.assertFalse(self.run_login()["connected"])
        with self.assertRaises(ValueError):
            self.login.token()
        self.plan = True
        self.assertTrue(self.run_login()["connected"])
        self.assertEqual(self.params["prompt"], "consent")
        self.assertFalse(self.login.status()["persistent"])
        self.assertFalse(auth.OAuthLogin(self.home).status()["connected"])

    def test_transient_and_terminal_refresh_errors(self):
        self.run_login()
        self.login.session["expires"] = 0
        self.request.side_effect = TimeoutError()
        with self.assertRaises(ValueError):
            self.login.token()
        self.assertTrue(self.login.status()["connected"])
        error = io.BytesIO(b'{"error":"invalid_grant"}')
        self.request.side_effect = HTTPError(auth.TOKEN, 400, "", {}, error)
        with self.assertRaises(ValueError):
            self.login.token()
        self.assertFalse(auth.OAuthLogin(self.home).status()["connected"])

    def test_cancel_pending(self):
        opened = threading.Event()
        self.browser.side_effect = lambda url: opened.set() or True
        self.login.start()
        self.assertTrue(opened.wait(2))
        self.assertTrue(self.login.status()["pending"])
        self.login.cancel()
        self.assertFalse(self.login.status()["pending"])
        self.assertFalse(self.login.status()["connected"])

    def test_cancel_is_not_a_logout(self):
        self.assertTrue(self.run_login()["connected"])
        original = self.login.path.read_bytes()
        self.login.cancel()  # A late click after the browser completed.
        self.assertTrue(self.login.status()["connected"])
        self.assertEqual(self.login.path.read_bytes(), original)

    def test_unreadable_registration_is_not_overwritten(self):
        self.assertTrue(self.run_login()["connected"])
        self.vault.return_value = None
        for raw in (self.login.path.read_bytes(), b"{"):
            self.login.path.write_bytes(raw)
            locked = auth.OAuthLogin(self.home)
            self.assertTrue(locked.status()["blocked"])
            with self.assertRaisesRegex(ValueError, "上書き"):
                locked.start("")
            with self.assertRaisesRegex(ValueError, "上書き"):
                locked.logout()
            self.assertEqual(self.login.path.read_bytes(), raw)
        self.browser.assert_called_once()

    def test_unconfirmed_revocation_and_locked_vault(self):
        self.run_login()
        self.vault.return_value = None
        locked = auth.OAuthLogin(self.home)
        self.assertTrue(locked.status()["error"])
        self.assertFalse(locked.status()["connected"])
        self.request.side_effect = TimeoutError()
        self.login.logout()
        self.assertTrue(self.login.status()["error"])
        self.assertNotIn("encrypted", json.loads(self.login.path.read_bytes()))


class RequestTests(unittest.TestCase):
    def test_reject_untrusted_endpoint(self):
        with patch.object(auth, "build_opener") as opener, self.assertRaises(auth._Failure):
            auth._request("https://auth.openai.com.invalid/revoke")
        opener.assert_not_called()
