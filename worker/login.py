"""Foundry sign-in helper for Windows. Run with Python 3.10 or later."""
import html
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser


SSH = [r"C:\Windows\System32\OpenSSH\ssh.exe", "-T", "-o", "BatchMode=yes",
       "-o", "StrictHostKeyChecking=yes", "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes",
       "-o", "ConnectTimeout=12", "foundry", "/usr/local/lib/foundry-worker/auth"]
ISSUER = "https://auth.openai.com"
USAGE = "https://chatgpt.com/settings/usage"
ERROR = "Could not complete sign-in. Restart the Foundry login helper."


class Problem(RuntimeError):
    pass


def remote(action, **values):
    request = json.dumps(dict(action=action, **values)).encode()
    result = subprocess.run(SSH, input=request, capture_output=True, timeout=50,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise Problem("Check the trusted VPS SSH connection and restart this helper.")
    reply = json.loads(result.stdout)
    if reply.get("error"):
        raise Problem(str(reply["error"]))
    return reply


def authorize(params):
    query = {k: params[k] for k in ("client_id", "ext_agent_host_id", "redirect_uri",
                                    "state", "nonce", "code_challenge")}
    if query["client_id"] == "dynamic_agent_client":
        query["agent_name_hint"] = "Foundry"
    query.update(response_type="code", code_challenge_method="S256",
                 scope="openid profile email offline_access resource.invoke chatgpt.tokens.use.direct",
                 resource="https://api.openai.com/v1")
    return ISSUER + "/api/accounts/authorize?" + urlencode(query)


STYLE = """body{max-width:540px;margin:8vh auto;padding:0 24px;background:#f4f6f7;
font:17px/1.5 system-ui,sans-serif;color:#263643}main{padding:32px;background:white;
border:1px solid #d8dfe3;border-radius:18px}h1{font-size:26px;line-height:1.2}
small{color:#436273;font-weight:650}a{color:#006858}li{margin:12px 0}
input{font:inherit}input[type=number]{width:4.5em}label{display:block;margin:18px 0}
button{cursor:pointer;background:#181818;color:white;border:0;border-radius:24px;
padding:12px 21px;font:600 16px system-ui}"""


class Listener(HTTPServer):
    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(6)
        return conn, addr

    def handle_error(self, *args):
        # Do not log request lines or callback parameters.
        pass


def one_each(raw):
    data = parse_qs(raw, keep_blank_values=True, max_num_fields=24)
    if any(len(value) != 1 for value in data.values()):
        raise ValueError
    return {key: value[0] for key, value in data.items()}


class Setup(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, content="", code=200, location=None):
        data = (f'<!doctype html><html lang="en"><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width, initial-scale=1">'
                f'<title>Foundry · ChatGPT sign-in</title><style>{STYLE}</style>'
                f'<main><small>Foundry &nbsp; / &nbsp; Private VPS</small>{content}</main></html>').encode()
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                         "base-uri 'none'; form-action 'self' https://auth.openai.com; frame-ancestors 'none'")
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, address):
        self.respond(code=303, location=address)

    def failed(self, message):
        self.server.finished = "failed"
        self.respond("<h1>Foundry is paused</h1><p>" + html.escape(message) + "</p>", 400)

    def do_GET(self):
        srv = self.server
        if self.headers.get("Host") != srv.host:
            return self.respond(code=403)
        if self.path == srv.start and not srv.receipt:
            return self.respond(f"""<h1>Connect Foundry to ChatGPT</h1>
            <p>Sign in to your personal ChatGPT account and allow Foundry to use your plan for AI requests.
            Keep the name <b>Foundry</b> so you can find it in Settings.</p>
            <p>After you return here, set the app limit below 100% and keep app credit use off.
            Foundry waits for your confirmation before starting any AI work.</p>
            <p>This window expires in 15 minutes. Only sign in at auth.openai.com.</p>
            <form action="/authorize" method="post">
            <input type="hidden" name="csrf" value="{srv.csrf}">
            <button>Continue with ChatGPT</button></form>""")
        if self.path == srv.review and srv.receipt:
            return self.respond(f"""<h1>Protect your included usage</h1>
            <p>Foundry has permission to use your ChatGPT plan. AI work is still paused.</p>
            <ol><li>Open <a href="{USAGE}" target="_blank" rel="noopener noreferrer">ChatGPT Settings → Usage</a>
            for the same personal account.</li>
            <li>Under <b>App limits</b>, choose <b>Foundry → Manage limits</b>.
            Set the weekly limit to <b>90%</b> or another value below 100%. Save it and check the saved value.</li>
            <li>Keep credit use for apps turned off. If the switch is unavailable, verify that
            Foundry’s saved limit is below 100%, which blocks app credit use.</li></ol>
            <p>Foundry cannot read these settings. If the cap is missing or you cannot verify it,
            close this page and leave the worker paused.</p>
            <form action="/confirm" method="post">
            <input type="hidden" name="csrf" value="{srv.csrf}">
            <label>Saved weekly limit <input type="number" name="cap" required min="1" max="99" step="1"> %</label>
            <label><input type="checkbox" name="off" value="yes" required>
            I checked the saved limit and app credit use is off or unavailable.</label>
            <button>Enable included usage only</button></form>""")
        try:
            parsed = urlsplit(self.path)
            if parsed.path != "/auth/callback" or srv.receipt or not srv.started:
                return self.respond(code=404)
            pairs = one_each(parsed.query)
            if (not secrets.compare_digest(pairs.get("state", ""), srv.params["state"])
                    or pairs.get("iss", ISSUER) != ISSUER):
                return self.respond(code=403)
            if "error" in pairs or not pairs.get("code"):
                return self.failed("Authorization was cancelled or declined. Restart the helper when ready.")
            result = remote("exchange", code=pairs["code"], state=pairs["state"],
                            client_id=pairs.get("client_id"))
            srv.receipt = result["receipt"]
            self.redirect(srv.review)
        except Problem as exc:
            self.failed(str(exc))
        except Exception:
            self.failed(ERROR)

    def do_POST(self):
        srv = self.server
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if (self.headers.get("Host") != srv.host or self.headers.get("Origin") != "http://" + srv.host
                    or not 0 < size <= 1024 or self.headers.get_content_type() != "application/x-www-form-urlencoded"):
                return self.respond(code=403)
            pairs = one_each(self.rfile.read(size).decode("ascii"))
            if not secrets.compare_digest(pairs.get("csrf", ""), srv.csrf):
                return self.respond(code=403)
            if self.path == "/authorize" and not srv.receipt:
                srv.started = True
                return self.redirect(authorize(srv.params))
            if self.path != "/confirm" or not srv.receipt:
                return self.respond(code=404)
            cap = int(pairs.get("cap", "0"))
            if not 0 < cap < 100 or pairs.get("off") != "yes":
                return self.redirect(srv.review)
            reply = remote("confirm", receipt=srv.receipt, cap=cap, credits_off=True)
            if reply.get("status") != "confirmed":
                return self.failed(ERROR)
            srv.finished = "confirmed"
            self.respond(f"""<h1>ChatGPT plan connected</h1>
            <p>Foundry recorded your confirmation. You can close this window.</p>
            <p>Keep your app limit below 100% and credit use off in
            <a href="{USAGE}" rel="noreferrer">ChatGPT Settings → Usage</a>.</p>""")
        except Problem as exc:
            self.failed(str(exc))
        except Exception:
            self.failed(ERROR)


def main():
    with Listener(("127.0.0.1", 0), Setup) as srv:
        srv.host = f"127.0.0.1:{srv.server_port}"
        srv.csrf = secrets.token_urlsafe(30)
        srv.start = "/start/" + secrets.token_urlsafe(24)
        srv.review = "/settings/" + secrets.token_urlsafe(24)
        srv.finished = srv.receipt = srv.started = False
        srv.timeout = 1
        deadline = time.monotonic() + 900
        srv.params = remote("begin", port=srv.server_port)
        if srv.params.get("redirect_uri") != "http://" + srv.host + "/auth/callback":
            raise Problem(ERROR)
        os.environ.pop("BROWSER", None)
        if not webbrowser.open("http://" + srv.host + srv.start, new=2):
            raise Problem("The sign-in window could not open. Check your default browser.")
        print("Complete ChatGPT sign-in and confirm the saved app limit in your browser.", flush=True)
        while not srv.finished and time.monotonic() < deadline:
            srv.handle_request()
        if srv.finished != "confirmed":
            raise Problem("Sign-in incomplete. Restart this helper to try again.")
        print("ChatGPT plan connected. App limit confirmation saved.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Problem as error:
        print(error, file=sys.stderr)
        sys.exit(1)
    except Exception:
        print(ERROR, file=sys.stderr)
        sys.exit(1)
