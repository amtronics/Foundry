"""VPS-side Sign in with ChatGPT for Foundry. Only metadata leaves this helper."""
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
import time
from urllib import error, parse, request
import uuid


HOME = Path("/var/lib/foundry-worker/auth")
ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
TOKEN_URL = ISSUER + "/api/accounts/oauth/token"
JWKS_URL = ISSUER + "/.well-known/jwks.json"
DIRECT = "chatgpt.tokens.use.direct"
LOGIN = "Sign in to ChatGPT with the Foundry login helper."
CAP = "Confirm the saved Foundry app limit and disabled app credit use."
RETRY = "ChatGPT authorization is unavailable. Retry later."
INVALID = "ChatGPT authorization could not be validated. Sign in again."
EXPIRED = "This sign-in attempt expired or changed. Restart the Foundry login helper."
UNUSABLE = {"invalid_grant", "invalid_refresh_token", "token_expired",
            "refresh_token_expired", "refresh_token_invalidated", "refresh_token_reused"}


class Denied(RuntimeError):
    """Only static, non-sensitive messages can be displayed to operators."""


def require(ok, message=INVALID):
    if not ok:
        raise Denied(message)


@contextmanager
def locked():
    import fcntl
    info = HOME.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o700, "Check Foundry credential directory permissions.")
    fd = os.open(HOME / "lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read(name):
    path = HOME / name
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and not info.st_mode & 0o077 and info.st_size < 131072)
        data = json.load(stream)
        require(isinstance(data, dict))
        return data


def write(name, data):
    fd, temp = tempfile.mkstemp(dir=HOME)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, HOME / name)
        directory = os.open(HOME, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temp).unlink(missing_ok=True)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, form=None):
    # Never forward OAuth forms to another endpoint, use an environment proxy,
    # or return exception text containing server bodies or request parameters.
    body = parse.urlencode(form).encode("ascii") if form else None
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(url, body, timeout=12) as response:
            require(response.status == 200, RETRY)
            result = json.loads(response.read(262144))
            require(isinstance(result, dict), RETRY)
            return result
    except error.HTTPError as exc:
        with exc:
            try:
                code = json.loads(exc.read(65536)).get("error")
                if isinstance(code, dict):
                    code = code.get("code")
            except Exception:
                code = None
            if isinstance(code, str) and code in UNUSABLE:
                if form and form.get("grant_type") == "refresh_token":
                    # Keep the issued client and validated identity for reauthorization.
                    old = read("session.json")
                    write("session.json", {k: old[k] for k in ("client_id", "sub")})
                raise Denied(LOGIN) from None
        raise Denied(RETRY) from None
    except (OSError, ValueError):
        raise Denied(RETRY) from None


def identity(token, client_id, nonce):
    import jwt
    try:
        header = jwt.get_unverified_header(token)
        require(header.get("alg") == "RS256" and header.get("kid"))
        keys = [key for key in fetch(JWKS_URL)["keys"]
                if key.get("kid") == header["kid"] and key.get("kty") == "RSA"
                and key.get("use", "sig") == "sig" and key.get("alg", "RS256") == "RS256"]
        require(len(keys) == 1)
        key = jwt.PyJWK.from_dict(keys[0], algorithm="RS256").key
        claims = jwt.decode(token, key, algorithms=["RS256"], issuer=ISSUER,
                            audience=client_id, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
        require(claims["iss"] == ISSUER and claims.get("azp", client_id) == client_id)
        if nonce is not None:
            require(secrets.compare_digest(claims.get("nonce", ""), nonce))
        require(isinstance(claims["sub"], str) and claims["sub"])
        return claims
    except Denied:
        raise
    except Exception:
        raise Denied(INVALID) from None


def valid_bearer(token):
    return isinstance(token, str) and re.fullmatch(
        r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", token) is not None


def grant(form, existing, nonce=None):
    now = int(time.time())
    response = fetch(TOKEN_URL, {**form, "resource": RESOURCE})
    require(str(response.get("token_type", "")).lower() == "bearer"
            and valid_bearer(response.get("access_token"))
            and isinstance(response.get("refresh_token"), str) and response["refresh_token"]
            and type(response.get("expires_in")) is int and 60 < response["expires_in"] <= 86400)
    scopes = response["scope"].split() if "scope" in response else existing.get("scopes", [])
    require(DIRECT in scopes and "resource.invoke" in scopes and "offline_access" in scopes,
            "Grant Foundry permission to use your ChatGPT plan during sign-in.")
    if nonce is not None or "id_token" in response:
        claims = identity(response.get("id_token"), form["client_id"], nonce)
        require(existing.get("sub", claims["sub"]) == claims["sub"])
        existing = {**existing, "sub": claims["sub"], "id_token": response["id_token"]}
    require(existing.get("sub") and existing.get("id_token"))
    return {**existing, "client_id": form["client_id"], "scopes": scopes,
            "saved_at": now, "expires_at": now + response["expires_in"],
            "access_token": response["access_token"], "refresh_token": response["refresh_token"]}


def challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def handle(message):
    """Under locked(), process the fixed SSH stdin protocol. No tokens in replies."""
    action = message["action"]
    now = int(time.time())
    account = read("session.json")
    if action == "status":
        return {"status": state(account)}
    if action == "begin":
        port = message["port"]
        require(type(port) is int and 1024 <= port <= 65535)
        host = read("host.json")
        if not host:
            host = {"id": uuid.uuid4().urn}
            write("host.json", host)
        require(uuid.UUID(host["id"]).urn == host["id"])
        verifier = secrets.token_urlsafe(64)
        params = {"state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32),
                  "redirect_uri": f"http://127.0.0.1:{port}/auth/callback",
                  "ext_agent_host_id": host["id"], "code_challenge": challenge(verifier),
                  "client_id": account.get("client_id", "dynamic_agent_client")}
        write("attempt.json", {**params, "verifier": verifier, "expires": now + 900})
        return params
    if action == "exchange":
        attempt = read("attempt.json")
        require(attempt.get("expires", 0) > now and
                secrets.compare_digest(attempt["state"], message["state"]), EXPIRED)
        write("attempt.json", {})
        client = message.get("client_id") or attempt["client_id"]
        require(isinstance(client, str) and re.fullmatch(r"[A-Za-z0-9_.-]{6,256}", client)
                and client != "dynamic_agent_client"
                and attempt["client_id"] in ("dynamic_agent_client", client)
                and account.get("client_id", client) == client)
        require(isinstance(message.get("code"), str) and 0 < len(message["code"]) < 8192)
        form = {"grant_type": "authorization_code", "client_id": client,
                "code": message["code"], "code_verifier": attempt["verifier"],
                "redirect_uri": attempt["redirect_uri"]}
        # A new token set cannot inherit any earlier credit-limit attestation.
        expected = {"sub": account["sub"]} if "sub" in account else {}
        updated = grant(form, expected, attempt["nonce"])
        receipt = secrets.token_urlsafe(32)
        write("session.json", {**updated, "pending": receipt, "deadline": attempt["expires"]})
        return {"receipt": receipt}
    if action == "confirm":
        require(account.get("deadline", 0) > now and
                secrets.compare_digest(account["pending"], message["receipt"]), EXPIRED)
        cap = message.get("cap")
        require(type(cap) is int and 1 <= cap < 100 and message.get("credits_off") is True, CAP)
        account.pop("pending")
        account.pop("deadline")
        write("session.json", {**account, "cap": cap, "credits_off": True, "confirmed_at": now})
        return {"status": "confirmed"}
    raise Denied(INVALID)


def state(account):
    if (not valid_bearer(account.get("access_token")) or not account.get("refresh_token")
            or DIRECT not in account.get("scopes", []) or not account.get("sub")
            or account.get("client_id") in (None, "", "dynamic_agent_client")):
        return LOGIN
    if (type(account.get("cap")) is not int or not 1 <= account["cap"] < 100
            or account.get("credits_off") is not True or not account.get("confirmed_at")):
        return CAP
    return "confirmed"


def status():
    try:
        with locked():
            return state(read("session.json"))
    except Exception:
        return RETRY


def access() -> str:
    """Return only the confirmed, direct-plan OAuth bearer. Never fall back."""
    try:
        with locked():
            account = read("session.json")
            result = state(account)
            require(result == "confirmed", result)
            if account["expires_at"] <= time.time() + 90:
                account = grant({"grant_type": "refresh_token", "client_id": account["client_id"],
                                 "refresh_token": account["refresh_token"]}, account)
                write("session.json", account)
            return account["access_token"]
    except Denied:
        raise
    except Exception:
        raise Denied(RETRY) from None


if __name__ == "__main__":
    try:
        with locked():
            reply = handle(json.loads(sys.stdin.buffer.read(32768)))
    except Denied as problem:
        reply = {"error": str(problem)}
    except Exception:
        reply = {"error": RETRY}
    print(json.dumps(reply))
