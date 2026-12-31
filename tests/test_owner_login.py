"""Owner sign-in over loopback, with a temporary session store and a simulated OAuth provider."""
from contextlib import closing
import hashlib
from html.parser import HTMLParser
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from http.server import HTTPServer
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import gateway
import owner_access
import server


SETTINGS = "/account/password"
PASSWORD = "lakeshoreberry7"  # Synthetic 15-character example, no symbols or capitals.


class HiddenToken(HTMLParser):
    value = None

    def handle_starttag(self, tag, attrs):
        field = dict(attrs)
        if tag == "input" and field.get("type") == "hidden" and field.get("name") == "token":
            self.value = field["value"]


class OwnerLoginTests(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(gateway, "STATE", self.state))
        self.enterContext(patch.object(gateway, "_pending", {}))
        self.profile = self.enterContext(patch.object(gateway, "github_profile", return_value={
            "login": gateway.OWNER[0], "id": gateway.OWNER[1],
        }))
        # Never read project files, even if the gateway accidentally allows an anonymous request.
        self.enterContext(patch.object(server.Handler, "do_GET", lambda h: h.reply({"workspace": True})))
        http = self.enterContext(HTTPServer(("127.0.0.1", 0), gateway.PrivateDashboard))
        self.address = http.server_address
        thread = Thread(target=http.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)

    def request(self, path, cookie="", form=None, status=200, headers=None):
        fields = {"Host": gateway.HOST, "X-Forwarded-Proto": "https"}
        if cookie:
            fields["Cookie"] = cookie
        if form is not None:
            fields.update({"Origin": gateway.BASE, "Content-Type": "application/x-www-form-urlencoded"})
        with closing(HTTPConnection(*self.address, timeout=10)) as conn:
            conn.request("GET" if form is None else "POST", path,
                         None if form is None else urlencode(form), fields | (headers or {}))
            response = conn.getresponse()
            body = response.read().decode()
            self.assertIn(response.status, (status,) if isinstance(status, int) else status, path)
            self.assertEqual(response.headers.get("Cache-Control"), "no-store")
            if form and form.get("password"):
                self.assertNotIn(form["password"], body + str(response.headers))
            return response.headers, body

    def cookie(self, headers, name=gateway.COOKIE):
        jar = SimpleCookie()
        for raw in headers.get_all("Set-Cookie", []):
            jar.load(raw)
        item = jar[name]
        self.assertTrue(item["secure"] and item["httponly"])
        self.assertEqual(item["path"], "/")
        self.assertEqual(item["samesite"], "Lax")
        return f"{name}={item.value}"

    def github(self, start=SETTINGS):
        headers, _ = self.request(start, status=302)
        url = urlsplit(headers["Location"])
        self.assertEqual((url.scheme, url.netloc), ("https", "github.com"))
        state, = parse_qs(url.query)["state"]
        path = "/oauth2/callback?" + urlencode({"code": "test", "state": state})
        flow = self.cookie(headers, gateway.FLOW)
        headers, _ = self.request(path, flow, status=303)
        self.assertEqual(headers["Location"], SETTINGS if start == SETTINGS else "/")
        self.request(path, flow, status=403)
        return self.cookie(headers)

    def token(self, owner):
        headers, body = self.request(SETTINGS, owner)
        self.assertIn("form-action 'self'", headers["Content-Security-Policy"])
        parser = HiddenToken()
        parser.feed(body)
        self.assertTrue(parser.value)
        return parser.value

    def save(self, owner, password=PASSWORD):
        data = {"password": password, "confirm": password, "token": self.token(owner)}
        headers, _ = self.request(SETTINGS, owner, data, 303)
        self.assertEqual(headers["Location"], SETTINGS + "?saved=1")
        self.request("/api/workspace", owner)

    def login(self, password=PASSWORD):
        headers, _ = self.request("/login", form={"password": password}, status=303)
        self.assertEqual(headers["Location"], "/")
        return self.cookie(headers)

    def test_setup_cannot_be_claimed_by_a_visitor_or_different_github_account(self):
        _, page = self.request("/")
        self.assertIn("/oauth2/github", page)
        self.assertNotIn('action="/login"', page)
        self.request("/api/workspace", status=401)
        form = {"password": PASSWORD, "confirm": PASSWORD, "token": "invalid"}
        self.request(SETTINGS, form=form, status=(401, 403))
        self.request("/login", form={"password": PASSWORD}, status=(401, 403))
        headers, _ = self.request(SETTINGS, status=302)
        state, = parse_qs(urlsplit(headers["Location"]).query)["state"]
        callback = "/oauth2/callback?" + urlencode({"state": state, "code": "test"})
        self.request(callback, status=403)
        self.profile.assert_not_called()
        self.profile.return_value = {"login": gateway.OWNER[0], "id": gateway.OWNER[1] + 1}
        headers, _ = self.request(callback, self.cookie(headers, gateway.FLOW), status=403)
        self.assertNotIn("Set-Cookie", headers)

    def test_existing_session_keeps_workspace_access_but_needs_github_to_set_password(self):
        raw = secrets.token_urlsafe(32)
        with closing(sqlite3.connect(self.state / "sessions.sqlite")) as db, db:
            db.execute("CREATE TABLE sessions (key BLOB PRIMARY KEY, expires INTEGER NOT NULL)")
            key = hashlib.sha256(raw.encode()).digest()
            db.execute("INSERT INTO sessions VALUES (?, ?)", (key, int(time.time()) + 3600))
        old = f"{gateway.COOKIE}={raw}"
        self.request("/api/workspace", old)
        self.request(SETTINGS, old, status=302)
        owner = self.github()
        self.save(owner)
        self.request("/api/workspace", old, status=401)
        for file in self.state.iterdir():
            if file.is_file():
                self.assertNotIn(PASSWORD.encode(), file.read_bytes())

    def test_open_settings_form_expires_before_the_dashboard_session(self):
        owner = self.github()
        form = {"password": PASSWORD, "confirm": PASSWORD, "token": self.token(owner)}
        with patch.object(owner_access.time, "time", return_value=time.time() + owner_access.FRESH + 1):
            self.request("/api/workspace", owner)
            self.request(SETTINGS, owner, form, 403)
            self.request(SETTINGS, owner, status=302)
        self.assertNotIn('action="/login"', self.request("/")[1])

    def test_invalid_forms_cannot_enable_a_password(self):
        owner = self.github()
        form = {"password": PASSWORD, "confirm": PASSWORD, "token": self.token(owner)}
        self.request(SETTINGS, owner, form | {"token": "invalid"}, 403)
        self.request(SETTINGS, owner, form, 403, {"Origin": "https://other.invalid"})
        self.request(SETTINGS, owner, form | {"confirm": "different"}, 400)
        for invalid in [PASSWORD[:-1], "x" * 129]:
            self.request(SETTINGS, owner, form | {"password": invalid, "confirm": invalid}, 400)
        self.assertNotIn('action="/login"', self.request("/")[1])

    def test_sign_in_requires_https_same_origin_and_form_then_logout_invalidates_cookie(self):
        self.save(self.github())
        self.assertIn('action="/login"', self.request("/")[1])
        form = {"password": PASSWORD}
        for headers in ({"Origin": "https://other.invalid"}, {"X-Forwarded-Proto": "http"},
                        {"Host": "other.invalid"}, {"Content-Type": "text/plain"}):
            response, _ = self.request("/login", form=form, status=(400, 403, 415), headers=headers)
            self.assertNotIn("Set-Cookie", response)
        logged_in = self.login()
        self.request("/api/workspace", logged_in)
        self.request("/oauth2/logout", logged_in, {}, 303)
        self.request("/api/workspace", logged_in, status=401)

    def test_changing_and_removing_password_require_github_and_revoke_other_sessions(self):
        owner = self.github()
        self.save(owner)
        user = self.login()
        self.request(SETTINGS, user, status=302)
        token = self.token(owner)
        self.request(SETTINGS, user, {"token": token, "password": PASSWORD, "confirm": PASSWORD}, 403)
        self.request(SETTINGS + "/disable", user, {"token": token}, 403)
        replacement = "willowbrook" * 11 + "islands"
        self.save(owner, replacement)
        self.request("/api/workspace", user, status=401)
        self.request("/login", form={"password": PASSWORD}, status=401)
        new_user = self.login(replacement)
        self.request(SETTINGS + "/disable", owner, {"token": "invalid"}, 403)
        self.request(SETTINGS + "/disable", owner, {"token": self.token(owner)}, 303)
        self.request("/api/workspace", new_user, status=401)
        self.request("/login", form={"password": replacement}, status=(401, 403))
        self.assertNotIn('action="/login"', self.request("/")[1])

    def test_throttling_preserves_github_recovery(self):
        self.save(self.github())
        for _ in range(5):
            self.request("/login", form={"password": PASSWORD + "no"}, status=401)
        self.request("/login", form={"password": PASSWORD}, status=429)
        self.request("/api/workspace", self.github("/oauth2/github"))
        recovery = self.github()
        self.save(recovery, "mapleleafgarden")
        self.request("/api/workspace", self.login("mapleleafgarden"))
