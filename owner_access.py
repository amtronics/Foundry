"""Single-owner sessions and opt-in password for the HTTPS gateway only."""
from contextlib import contextmanager, closing
import hashlib
import re
import secrets
import sqlite3
import time
import unicodedata


LIFETIME = 30 * 86400
FRESH = 10 * 60
MIN_LENGTH = 15
MAX_LENGTH = 128


def password_error(password, confirm):
    if password != confirm:
        return "The passwords don’t match. Enter them again."
    value = unicodedata.normalize("NFC", password)
    if not MIN_LENGTH <= len(value) <= MAX_LENGTH:
        return "Use 15 to 128 characters. Letters and numbers are enough."
    if not value.strip() or len(set(value)) == 1 or value.casefold() in {
        "123456789012345", "1234567890123456", "12345678901234567890",
        "passwordpassword", "password12345678", "foundry123456789",
        "qwertyuiopasdfgh", "abcdefghijklmnopqrstuvwxyz",
    }:
        return "That password is easy to guess. Try a few unrelated words."
    return ""


def _verifier(password, salt):
    value = unicodedata.normalize("NFC", password)
    return hashlib.scrypt(value.encode("utf-8"), salt=salt, n=2**17, r=8, p=1,
                          dklen=32, maxmem=192 * 1024 * 1024)


def _key(raw):
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", raw):
        return hashlib.sha256(raw.encode("ascii")).digest()


@contextmanager
def _store(state, *, write=False):
    # Keep the original two-column sessions schema compatible with existing logins.
    with closing(sqlite3.connect(state / "sessions.sqlite", timeout=3)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS sessions (key BLOB PRIMARY KEY, expires INTEGER NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS github_checks (key BLOB PRIMARY KEY, until INTEGER NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS owner_password (
            id INTEGER PRIMARY KEY CHECK (id=1), salt BLOB NOT NULL, verifier BLOB NOT NULL,
            failures INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0)""")
        if write:
            # Serialize verify + session creation with reset, removal and rate limiting.
            # This also limits scrypt to one active derivation on this small server.
            db.execute("BEGIN IMMEDIATE")
        yield db


def _insert(db, key, now):
    db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
    db.execute("DELETE FROM github_checks WHERE until<=?", (now,))
    db.execute("INSERT INTO sessions(key, expires) VALUES (?, ?)", (key, now + LIFETIME))


def _fresh(db, key, now):
    return bool(db.execute("""SELECT 1 FROM sessions JOIN github_checks USING(key)
                              WHERE key=? AND expires>? AND until>?""", (key, now, now)).fetchone())


def session(state, action, raw):
    key = _key(raw)
    if not key:
        return False
    with _store(state, write=action in ("new", "end")) as db:
        now = int(time.time())
        if action == "new":
            # Only the verified OAuth callback creates a fresh GitHub session.
            _insert(db, key, now)
            db.execute("INSERT INTO github_checks VALUES (?, ?)", (key, now + FRESH))
        elif action == "end":
            db.execute("DELETE FROM github_checks WHERE key=?", (key,))
            db.execute("DELETE FROM sessions WHERE key=?", (key,))
        elif action == "fresh":
            return _fresh(db, key, now)
        elif action == "check":
            return bool(db.execute("SELECT 1 FROM sessions WHERE key=? AND expires>?", (key, now)).fetchone())
        else:
            raise ValueError("Invalid session action")


def enabled(state):
    with _store(state) as db:
        return bool(db.execute("SELECT 1 FROM owner_password WHERE id=1").fetchone())


def change(state, raw, password):
    """The caller must validate the form and supply None only for explicit removal."""
    key = _key(raw)
    with _store(state, write=True) as db:
        if not _fresh(db, key, int(time.time())):
            return False
        if password is None:
            db.execute("DELETE FROM owner_password")
        else:
            if password_error(password, password):
                raise ValueError("Invalid password")
            salt = secrets.token_bytes(16)
            db.execute("INSERT OR REPLACE INTO owner_password(id,salt,verifier) VALUES (1,?,?)",
                       (salt, _verifier(password, salt)))
        db.execute("DELETE FROM sessions WHERE key<>?", (key,))
        db.execute("DELETE FROM github_checks WHERE key<>?", (key,))
        return True


def sign_in(state, password):
    """Return (new session, seconds to wait). Throttle the one account across all IPs."""
    with _store(state, write=True) as db:
        row = db.execute("SELECT salt,verifier,failures,retry_at FROM owner_password WHERE id=1").fetchone()
        if not row:
            return None, 0
        salt, verifier, failures, retry_at = row
        now = int(time.time())
        if retry_at > now:
            return None, retry_at - now
        if (len(password) <= MAX_LENGTH
                and secrets.compare_digest(_verifier(password, salt), verifier)):
            db.execute("UPDATE owner_password SET failures=0,retry_at=0 WHERE id=1")
            raw = secrets.token_urlsafe(32)
            _insert(db, _key(raw), now)
            return raw, 0
        failures = min(failures + 1, 9)
        delay = min(900, 60 * 2 ** (failures - 5)) if failures >= 5 else 0
        db.execute("UPDATE owner_password SET failures=?,retry_at=? WHERE id=1", (failures, now + delay))
        return None, 0
