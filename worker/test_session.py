"""Offline tests for Foundry OAuth. No API, browser, or SSH connection."""
from contextlib import closing, nullcontext
import copy
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib import error, parse

import login
import session as s


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.files = {}
        for replacement in (
            patch.object(s, "read", lambda name: copy.deepcopy(self.files.get(name, {}))),
            patch.object(s, "write", lambda name, record: self.files.update({name: copy.deepcopy(record)})),
            patch.object(s, "locked", nullcontext),
            patch.object(s, "identity", return_value={"sub": "user"}),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)
        self.tokens = {"access_token": "first.fresh.bearer", "refresh_token": "rotation-one",
                       "scope": s.DIRECT + " offline_access resource.invoke openid",
                       "expires_in": 3600, "id_token": "fake", "token_type": "Bearer"}

    def begin(self):
        return s.handle({"action": "begin", "port": 51344})

    def exchange(self, params, client="oaiapp_example"):
        payload = {"action": "exchange", "state": params["state"],
                   "client_id": client, "code": "offline-test"}
        with patch.object(s, "fetch", return_value=self.tokens) as fetch:
            result = s.handle(payload)
        args = fetch.call_args.args[1]
        self.assertEqual(args["redirect_uri"], params["redirect_uri"])
        self.assertEqual(args["resource"], s.RESOURCE)
        self.assertEqual(s.challenge(args["code_verifier"]), params["code_challenge"])
        self.assertEqual(set(result), {"receipt"})
        return result

    def confirm(self, receipt, cap=90, off=True):
        return s.handle(dict(receipt, action="confirm", cap=cap, credits_off=off))

    def test_registered_and_returning_sign_in(self):
        initial = self.begin()
        self.assertNotIn("verifier", initial)
        self.assertEqual(initial["client_id"], "dynamic_agent_client")
        self.assertIn("agent_name_hint=Foundry", login.authorize(initial))
        receipt = self.exchange(initial)
        self.assertEqual(s.status(), s.CAP)
        with self.assertRaises(s.Denied):
            s.access()
        self.confirm(receipt)
        self.assertEqual(s.access(), self.tokens["access_token"])
        with self.assertRaises(s.Denied):
            self.confirm(receipt)
        again = self.begin()
        self.assertEqual(again["client_id"], "oaiapp_example")
        self.assertNotIn("agent_name_hint", login.authorize(again))
        self.assertNotEqual(again["state"], initial["state"])
        self.assertEqual(again["ext_agent_host_id"], initial["ext_agent_host_id"])
        self.exchange(again, client=None)
        self.assertEqual(s.status(), s.CAP)

    def test_no_authorization_code_in_arguments_or_output(self):
        import subprocess
        with patch.object(login.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=b'{"status":"confirmed"}')) as run:
            login.remote("exchange", code="opaque_code")
            self.assertNotIn("opaque_code", repr(run.call_args.args))
            self.assertTrue(run.call_args.kwargs["capture_output"])
            self.assertIn(b"opaque_code", run.call_args.kwargs["input"])
            self.assertIn("StrictHostKeyChecking=yes", run.call_args.args[0])
        with self.assertRaises(ValueError):
            login.one_each("state=1&state=2")

    def test_bad_cap_and_missing_confirmation(self):
        receipt = self.exchange(self.begin())
        for cap, off in [(100, True), (0, True), (-12, True), (True, True), (90, False), (90, 1)]:
            with self.assertRaises(s.Denied):
                self.confirm(receipt, cap, off)
        with self.assertRaises(s.Denied):
            self.confirm({"receipt": "wrong"})
        self.files["session.json"]["deadline"] = 0
        with self.assertRaises(s.Denied):
            self.confirm(receipt)
        with self.assertRaises(s.Denied):
            s.access()

    def test_scope_and_issued_client_mandatory(self):
        with self.assertRaises(s.Denied):
            self.exchange(self.begin(), client=None)
        self.tokens["scope"] = "openid email offline_access resource.invoke"
        with self.assertRaises(s.Denied):
            self.exchange(self.begin())
        self.assertEqual(s.status(), s.LOGIN)

    def test_replay_or_wrong_user_rejected(self):
        params = self.begin()
        with self.assertRaises(s.Denied):
            self.exchange(dict(params, state="wrong"))
        self.confirm(self.exchange(params))
        with self.assertRaises(s.Denied):
            self.exchange(params)
        with self.assertRaises(s.Denied):
            self.exchange(self.begin(), "oaiapp_other")
        with patch.object(s, "identity", return_value={"sub": "other"}):
            with self.assertRaises(s.Denied):
                self.exchange(self.begin())
        self.assertEqual(s.status(), "confirmed")

    def test_invalid_bearer_rejected(self):
        self.tokens["access_token"] = "sk-not-an-oauth-token"
        with self.assertRaises(s.Denied):
            self.exchange(self.begin())

    def test_rotating_refresh_and_no_duplicate(self):
        self.confirm(self.exchange(self.begin()))
        self.files["session.json"]["expires_at"] = 0
        replacement = dict(self.tokens, access_token="second.fresh.bearer", refresh_token="rotation-two")
        del replacement["scope"], replacement["id_token"]
        with patch.object(s, "fetch", return_value=replacement) as fetch:
            self.assertEqual(s.access(), "second.fresh.bearer")
            self.assertEqual(s.access(), "second.fresh.bearer")
            self.assertEqual(fetch.call_count, 1)
            form = fetch.call_args.args[1]
            self.assertNotIn("scope", form)
            self.assertEqual(form["grant_type"], "refresh_token")
            self.assertEqual(form["refresh_token"], "rotation-one")
        self.assertEqual(self.files["session.json"]["refresh_token"], "rotation-two")

    def test_invalid_grant_forgets_tokens_and_preserves_identity(self):
        self.confirm(self.exchange(self.begin()))
        self.files["session.json"]["expires_at"] = 0
        with patch.object(s.request, "build_opener") as opener:
            opener.return_value.open.side_effect = error.HTTPError(
                "redacted", 400, "", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
            with self.assertRaisesRegex(s.Denied, "Sign in"):
                s.access()
        self.assertEqual(set(self.files["session.json"]), {"client_id", "sub"})
        self.assertEqual(self.begin()["client_id"], "oaiapp_example")


class LoopbackTests(unittest.TestCase):
    def test_mock_browser(self):
        def reply(action, **kw):
            return {"exchange": {"receipt": "mockreceipt"}, "confirm": {"status": "confirmed"}}[action]

        with login.Listener(("127.0.0.1", 0), login.Setup) as srv, patch.object(
                login, "remote", side_effect=reply) as rpc:
            srv.host = "127.0.0.1:" + str(srv.server_port)
            srv.csrf, srv.start, srv.review = "csrf-token", "/start-test", "/review-test"
            srv.finished = srv.receipt = srv.started = False
            srv.params = {"client_id": "dynamic_agent_client", "state": "state-test",
                          "nonce": "nonce-test", "ext_agent_host_id": "test", "code_challenge": "mock",
                          "redirect_uri": "http://" + srv.host + "/auth/callback"}
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()

            def attempt(method, path, expected, **params):
                with closing(http.client.HTTPConnection(srv.host, timeout=5)) as client:
                    body = parse.urlencode(params) if params else None
                    client.request(method, path, body, {"Origin": "http://" + srv.host,
                                                        "Content-Type": "application/x-www-form-urlencoded"})
                    response = client.getresponse()
                    self.assertEqual(response.status, expected)
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    self.assertNotIn(b"opaque-test", response.read())
                    return response.getheader("Location")

            try:
                attempt("GET", srv.start, 200)
                attempt("POST", "/authorize", 403, csrf="wrong")
                target = attempt("POST", "/authorize", 303, csrf=srv.csrf)
                self.assertTrue(target.startswith(login.ISSUER + "/api/accounts/authorize?"))
                attempt("GET", "/auth/callback?code=opaque-test&state=bad", 403)
                self.assertEqual(rpc.call_count, 0)
                callback = "/auth/callback?code=opaque-test&state=state-test&client_id=oaiapp_mock"
                self.assertEqual(attempt("GET", callback, 303), srv.review)
                attempt("GET", srv.review, 200)
                attempt("POST", "/confirm", 303, csrf=srv.csrf, cap="100", off="yes")
                self.assertEqual(rpc.call_count, 1)
                attempt("POST", "/confirm", 200, csrf=srv.csrf, cap="90", off="yes")
                self.assertEqual(rpc.call_count, 2)
                self.assertEqual(srv.finished, "confirmed")
            finally:
                srv.shutdown()
                thread.join(5)


class CryptoTests(unittest.TestCase):
    def test_signed_tokens_and_nonce(self):
        try:
            import jwt
            from cryptography.hazmat.primitives.asymmetric import rsa
        except ImportError:
            self.skipTest("Requires PyJWT and cryptography on the VPS")
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
        jwks = {"keys": [dict(public, kid="key")]}
        now = int(time.time())
        claims = dict(sub="owner", iat=now, exp=now+60, iss=s.ISSUER, aud="testclient", nonce="testnonce")
        token = jwt.encode(claims, private, algorithm="RS256", headers={"kid": "key"})
        with patch.object(s, "fetch", return_value=jwks):
            self.assertEqual(s.identity(token, "testclient", "testnonce")["sub"], "owner")
            for client, nonce in (("otherclient", "testnonce"), ("testclient", "bad")):
                with self.assertRaises(s.Denied):
                    s.identity(token, client, nonce)
            with self.assertRaises(s.Denied):
                s.identity(token + "bad", "testclient", "testnonce")

    @unittest.skipUnless(sys.platform == "linux", "Uses Linux file locks and owner permissions")
    def test_real_files(self):
        with tempfile.TemporaryDirectory() as path, patch.object(s, "HOME", s.Path(path)):
            with s.locked():
                s.write("session.json", {"test": True})
                self.assertEqual(s.read("session.json"), {"test": True})
                self.assertEqual(os.stat(s.HOME / "session.json").st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
