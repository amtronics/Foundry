"""Private HTTPS dashboard. Only the pinned GitHub owner can set a password."""
import base64
import hashlib
import hmac
import http.client
from http.cookies import SimpleCookie, CookieError
import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import server
import owner_access
import owner_ui
import voiceos
import factory

WORKER_KEY = Path("/run/foundry/voiceos-worker")

HOST = "foundry.amintronics.uk"
BASE = "https://" + HOST
CALLBACK = BASE + "/oauth2/callback"
CLIENT = SECRET = ""
OWNER = ("amtronics", 72359346)
STATE = Path("/var/lib/foundry")
LIFETIME = owner_access.LIFETIME
_form_secret = secrets.token_bytes(32)
SETTINGS = "/account/password"
COOKIE = "__Host-foundry"
FLOW = "__Host-foundry-flow"
_pending = {}
_lock = threading.Lock()


def issue_flow(settings=False):
    binder, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    with _lock:
        now = time.monotonic()
        while _pending and (len(_pending) >= 2048 or next(iter(_pending.values()))[0] <= now):
            del _pending[next(iter(_pending))]
        _pending[binder] = now + 600, nonce, verifier, settings
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    url = "https://github.com/login/oauth/authorize?" + urlencode({
        "client_id": CLIENT, "redirect_uri": CALLBACK, "state": nonce,
        "scope": "", "allow_signup": "false", "code_challenge_method": "S256",
        "code_challenge": challenge,
    })
    return url, binder


def consume_flow(binder, state):
    with _lock:
        item = _pending.get(binder)
        if item and item[0] > time.monotonic() and state.isascii() and secrets.compare_digest(state, item[1]):
            return _pending.pop(binder)[2:]


def github_json(host, method, path, headers, data=None):
    # Fixed HTTPS destinations only. Do not follow redirects with credentials.
    conn = http.client.HTTPSConnection(host, timeout=10)
    try:
        conn.request(method, path, body=data, headers={
            "Accept": "application/json", "User-Agent": "Foundry-owner-login", **headers})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("GitHub request denied")
        value = json.loads(response.read(65537))
        if not isinstance(value, dict):
            raise ValueError("Invalid provider response")
        return value
    finally:
        conn.close()


def github_profile(code, verifier):
    token = github_json("github.com", "POST", "/login/oauth/access_token",
                        {"Content-Type": "application/x-www-form-urlencoded"},
                        urlencode({"client_id": CLIENT, "client_secret": SECRET,
                                   "redirect_uri": CALLBACK, "code": code,
                                   "code_verifier": verifier}))
    # Use a new, dedicated OAuth App with public profile access only.
    if token.get("scope") or not token.get("access_token"):
        raise ValueError("Expected public profile access only")
    return github_json("api.github.com", "GET", "/user",
                       {"Authorization": "Bearer " + token["access_token"]})


def session(action, raw):
    return owner_access.session(STATE, action, raw)


def form_token(raw):
    return hmac.digest(_form_secret, raw.encode("ascii"), "sha256").hex()


def cookie(name, value, seconds):
    return f"{name}={value}; Path=/; Max-Age={seconds}; HttpOnly; Secure; SameSite=Lax"


class PrivateDashboard(server.Handler):
    def log_message(self, *args):
        # OAuth callback URLs include short-lived authorization codes.
        pass

    def secure_request(self):
        return (self.headers.get_all("Host") == [HOST]
                and self.headers.get_all("X-Forwarded-Proto") == ["https"]
                and self.path.startswith("/"))

    def read_cookie(self, name):
        jar = SimpleCookie()
        try:
            jar.load(self.headers.get("Cookie", ""))
            return jar[name].value if name in jar else ""
        except CookieError:
            return ""

    def redirect(self, location, *cookies, status=303):
        self.send_response(status)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", "0")
        for item in cookies:
            self.send_header("Set-Cookie", item)
        self.end_headers()

    def deny(self, status=403):
        self.reply({"error": "Dashboard access denied. Open the Foundry home page to sign in."}, status)

    def owner_page(self, view, *, status=200, retry=0, **fields):
        page = owner_ui.page(view, **fields)
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                         "style-src 'self'; img-src 'self'; form-action 'self'")
        if retry:
            self.send_header("Retry-After", str(retry))
        self.end_headers()
        self.wfile.write(page)

    def start_github(self, settings=False):
        target, binder = issue_flow(settings)
        return self.redirect(target, cookie(FLOW, binder, 600), status=302)

    def callback(self, query):
        values = parse_qs(query)
        if len(values.get("code", [])) != 1 or len(values.get("state", [])) != 1:
            return self.deny()
        flow = consume_flow(self.read_cookie(FLOW), values["state"][0])
        if not flow:
            return self.deny()
        verifier, settings = flow
        try:
            profile = github_profile(values["code"][0], verifier)
        except (OSError, ValueError, TypeError, http.client.HTTPException):
            return self.reply({"error":"GitHub sign-in failed. Check the dedicated OAuth app and try again."}, 502)
        if (profile.get("login"), profile.get("id")) != OWNER:
            return self.deny()
        key = secrets.token_urlsafe(32)
        session("new", key)
        session("end", self.read_cookie(COOKIE))
        self.redirect(SETTINGS if settings else "/", cookie(FLOW, "", 0), cookie(COOKIE, key, LIFETIME))

    def do_GET(self):
        if not self.secure_request():
            return self.deny()
        url = urlsplit(self.path)
        if url.path in ("/login.css", "/login-logo.svg"):
            name, mime = ("login.css", "text/css") if url.path == "/login.css" else ("logo.svg", "image/svg+xml")
            return self.send((factory.ROOT / "ui" / name).read_bytes(), mime)
        if url.path == "/oauth2/github":
            return self.start_github()
        if url.path == "/oauth2/callback":
            return self.callback(url.query)
        key = self.read_cookie(COOKIE)
        if url.path == SETTINGS:
            if not session("fresh", key):
                return self.start_github(settings=True)
            enabled = owner_access.enabled(STATE)
            notice = ""
            if url.query == "saved=1":
                notice = ("Password saved. You can use it next time you sign in." if enabled else
                          "Password removed. Use GitHub to sign in.")
            return self.owner_page("settings", enabled=enabled, token=form_token(key), notice=notice)
        if url.path == "/oauth2/signed-out":
            return self.owner_page("login", enabled=owner_access.enabled(STATE), notice="You’re signed out.")
        if not session("check", key):
            if url.path not in ("/", "/index.html", "/login"):
                return self.deny(401)
            return self.owner_page("login", enabled=owner_access.enabled(STATE))
        if url.path == "/login":
            return self.redirect("/")
        if url.path == "/oauth2/logout":
            return self.owner_page("logout")
        return super().do_GET()

    def read_form(self, expected):
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") is not None
                or len(self.headers.get_all("Content-Type", [])) != 1
                or self.headers.get_content_type() != "application/x-www-form-urlencoded"
                or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0])
                or not 0 < int(lengths[0]) <= 4096):
            raise ValueError()
        data = self.rfile.read(int(lengths[0]))
        if len(data) != int(lengths[0]):
            raise ValueError()
        fields = parse_qs(data.decode("ascii"), keep_blank_values=True, strict_parsing=True,
                          errors="strict", max_num_fields=len(expected))
        if fields.keys() != expected or any(len(v) != 1 for v in fields.values()):
            raise ValueError()
        return {key: value[0] for key, value in fields.items()}

    def password_login(self):
        try:
            fields = self.read_form({"password"})
        except ValueError:
            return self.deny(400)
        key, wait = owner_access.sign_in(STATE, fields["password"])
        if wait:
            return self.owner_page("login", enabled=True, status=429, retry=wait,
                                   error=f"Try again in {wait} seconds or sign in with GitHub.")
        if not key:
            return self.owner_page("login", enabled=owner_access.enabled(STATE), status=401,
                                   error="Couldn’t sign in. Check your password or use GitHub.")
        return self.redirect("/", cookie(COOKIE, key, LIFETIME))

    def password_settings(self, key):
        if not session("fresh", key):
            return self.owner_page("verify", status=403)
        remove = self.path == SETTINGS + "/disable"
        try:
            fields = self.read_form({"token"} if remove else {"token", "password", "confirm"})
        except ValueError:
            return self.deny(400)
        token = form_token(key)
        if not fields["token"].isascii() or not secrets.compare_digest(token, fields["token"]):
            return self.owner_page("verify", status=403)
        if not remove:
            error = owner_access.password_error(fields["password"], fields["confirm"])
            if error:
                return self.owner_page("settings", enabled=owner_access.enabled(STATE),
                                       status=400, token=token, error=error)
        if not owner_access.change(STATE, key, fields.get("password")):
            return self.owner_page("verify", status=403)
        return self.redirect(SETTINGS + "?saved=1")

    def worker_request(self):
        # Independent of GitHub sessions. A worker has no generic dashboard or job creation rights.
        if (not self.secure_request() or self.headers.get("Origin") is not None
                or self.headers.get("Cookie") is not None or self.headers.get("Sec-Fetch-Site") is not None
                or self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding") is not None):
            return self.deny()
        try:
            key = WORKER_KEY.read_bytes().strip()
        except OSError:
            return self.deny()
        supplied = self.headers.get_all("X-Foundry-Worker", [])
        if (len(key) != 64 or len(supplied) != 1 or not supplied[0].isascii()
                or not secrets.compare_digest(key, supplied[0].encode("ascii"))):
            return self.deny()
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not 1 <= int(lengths[0]) <= 48000:
                raise ValueError()
            data = json.loads(self.rfile.read(int(lengths[0])))
            if not isinstance(data, dict) or data.get("action") not in (
                    "peek", "heartbeat", "claim", "progress", "finish"):
                raise ValueError()
            return self.reply(voiceos.worker(data))
        except factory.Problem as exc:
            return self.reply({"error": str(exc)}, 409)
        except (ValueError, KeyError, TypeError):
            return self.reply({"error": "Invalid worker request."}, 400)

    def do_POST(self):
        if self.path == "/api/voiceos/worker":
            return self.deny()  # Queue operations are local to the VPS.
        if not self.secure_request() or self.headers.get_all("Origin") != [BASE]:
            return self.deny()
        key = self.read_cookie(COOKIE)
        if self.path in ("/login", SETTINGS, SETTINGS + "/disable"):
            if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                return self.deny()
            if self.path == "/login":
                return self.password_login()
            return self.password_settings(key)
        if not session("check", key):
            return self.deny(401)
        if self.path == "/oauth2/logout":
            session("end", key)
            return self.redirect("/oauth2/signed-out", cookie(COOKIE, "", 0))
        return super().do_POST()


if __name__ == "__main__":
    os.umask(0o077)
    CLIENT = os.environ["GITHUB_CLIENT_ID"]
    SECRET = Path("/run/foundry/github").read_text().strip()
    if not CLIENT or not SECRET:
        raise SystemExit("Missing GitHub OAuth configuration.")
    server.Handler = PrivateDashboard
    server.serve_dashboard("0.0.0.0", 3000)
