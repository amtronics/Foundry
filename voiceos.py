"""Permanent VoiceOS connection and serial work queue.

Only the authenticated dashboard can enqueue and cancel. The worker transport
authenticates separately and must never expose commands or leases to the UI.
No shell, repository checkout, GitHub credential or production access here.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets
import sqlite3
import time
import uuid

import factory as f
import check_profiles as profiles

SLUG = "amtronics/VoiceOS"
LEASE_SECONDS = 3600
EVIDENCE_STATES = ("pending", "running", "passed", "failed", "skipped", "blocked")
FINISH_STATES = ("passed", "review", "failed", "blocked")
EMPTY = {"phase": "Queued", "summary": "", "branch": "", "revision": "",
         "agents": [], "checks": [], "pr_url": ""}


def _date(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="milliseconds")


def _body(body, allowed):
    if not isinstance(body, dict) or set(body).difference(allowed):
        raise f.Problem("Unexpected VoiceOS request fields.")


def _text(value, name, limit, *, optional=False):
    if value == "" and optional:
        return ""
    value = f.clean(value, name, limit)
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value):
        raise f.Problem("Invalid characters in " + name + ".")
    return value


def _match(value, pattern, label):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise f.Problem("Invalid " + label + ".")
    return value


def _revision(value):
    return _match(value, r"[0-9a-f]{40}", "main revision")


def _evidence(items):
    if not isinstance(items, list) or len(items) > 32:
        raise f.Problem("Expected up to 32 results.")
    result, names = [], set()
    for item in items:
        _body(item, {"name", "status", "summary"})
        name = _text(item.get("name"), "result name", 120)
        if name.casefold() in names or item.get("status") not in EVIDENCE_STATES:
            raise f.Problem("Check result names and states.")
        names.add(name.casefold())
        result.append(dict(name=name, status=item["status"],
                           summary=_text(item.get("summary", ""), "result summary", 1000, optional=True)))
    return result


def _save(db, task, now, *, secret=None):
    task["updated"] = _date(now)
    # The plaintext reservation is returned only to the original claimant.
    digest = hashlib.sha256(secret.encode("ascii")).hexdigest() if secret else None
    db.execute("""UPDATE tasks SET payload=?, status=?, expires=?,
                  digest=CASE WHEN ?='running' THEN coalesce(?,digest) ELSE NULL END
                  WHERE id=?""",
               (json.dumps(task), task["status"], now+LEASE_SECONDS if task["status"] == "running" else None,
                task["status"], digest, task["id"]))


@contextmanager
def _transaction():
    folder = f.ROOT / ".cloud"
    path = folder / "voiceos.sqlite"
    if folder.is_symlink() or path.is_symlink():
        raise f.Problem("Unexpected VoiceOS storage path.")
    folder.mkdir(mode=0o700, exist_ok=True)
    try:
        with _connect(path) as db:
            # BEGIN IMMEDIATE covers eligibility, claims and updates across processes.
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                seq INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, request_id TEXT UNIQUE NOT NULL,
                status TEXT NOT NULL, payload TEXT NOT NULL, digest TEXT, expires REAL)""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_running ON tasks(status)
                          WHERE status='running'""")
            db.execute("""CREATE TABLE IF NOT EXISTS worker (
                id INTEGER PRIMARY KEY, last_seen TEXT NOT NULL, revision TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS check_profile (
                id INTEGER PRIMARY KEY CHECK (id=1), revision TEXT NOT NULL, profile TEXT NOT NULL)""")
            now = time.time()
            expired = db.execute("SELECT payload FROM tasks WHERE status='running' AND expires<=?",
                                 (now,)).fetchone()
            if expired:
                task = json.loads(expired[0])
                task.update(status="blocked", phase="Worker disconnected",
                            summary="The worker lease expired. Check the saved branch and any draft before retrying.")
                for item in task["agents"] + task["checks"]:
                    if item["status"] in ("running", "pending"):
                        item["status"] = "blocked"
                _save(db, task, now)
            yield db, now
    except sqlite3.Error as error:
        raise f.Problem("VoiceOS queue unavailable. Try again shortly.") from error


@contextmanager
def _connect(path):
    db = sqlite3.connect(path, timeout=5)
    try:
        with db:
            yield db
    finally:
        db.close()


def worker_status():
    try:
        data = json.loads((f.ROOT / ".cloud" / "vps-status.json").read_bytes())
        age = time.time() - int(data["checked"])
        status = str(data["status"])[:160]
        if 0 <= age <= (3600 if status.startswith("Running") else 240):
            return dict(status="VPS · " + status, checked=_date(int(data["checked"])))
    except (OSError, KeyError, ValueError, TypeError, OverflowError):
        pass
    return dict(status="VPS · Waiting for check-in", checked="")


def vps_status():
    return worker_status()["status"]


def workspace():
    """The browser gets only public task data. Never return the reservation table."""
    with _transaction() as (db, _):
        seen = db.execute("SELECT last_seen, revision FROM worker WHERE id=1").fetchone()
        plan = db.execute("SELECT profile FROM check_profile WHERE id=1 AND revision=?",
                          (seen[1] if seen else "",)).fetchone()
        rows = db.execute("SELECT payload FROM tasks ORDER BY seq DESC")
        return dict(slug=SLUG, base="main", revision=seen[1] if seen else "",
                    profile=json.loads(plan[0]) if plan else None,
                    last_seen=seen[0] if seen else "", worker=vps_status(),
                    tasks=[json.loads(row[0]) for row in rows])


def create(body):
    _body(body, {"title", "brief", "mode", "request_id"})
    title = _text(body.get("title"), "title", 100)
    brief = _text(body.get("brief"), "brief", 4000)
    mode = body.get("mode")
    if mode not in ("maintain", "extend", "verify"):
        raise f.Problem("Choose a VoiceOS task mode.")
    try:
        request_id = str(uuid.UUID(str(body.get("request_id"))))
    except ValueError as error:
        raise f.Problem("A unique request ID is required.") from error
    with _transaction() as (db, now):
        existing = db.execute("SELECT payload FROM tasks WHERE request_id=?", (request_id,)).fetchone()
        if existing:
            task = json.loads(existing[0])
            if (task["title"], task["brief"], task["mode"]) != (title, brief, mode):
                raise f.Problem("This request ID already belongs to a different brief.")
            return {"id": task["id"]}
        key = "voiceos-" + secrets.token_hex(6)
        task = dict(EMPTY, id=key, title=title, brief=brief, mode=mode, status="queued",
                    created=_date(now), updated=_date(now))
        db.execute("INSERT INTO tasks(id,request_id,status,payload) VALUES(?,?,?,?)",
                   (key, request_id, "queued", json.dumps(task)))
        return {"id": key}


def _lookup(db, body):
    key = _match(body.get("id"), r"voiceos-[0-9a-f]{12}", "VoiceOS task ID")
    found = db.execute("SELECT payload,digest FROM tasks WHERE id=?", (key,)).fetchone()
    if not found:
        raise f.Problem("Unknown VoiceOS task.")
    return json.loads(found[0]), found[1]


def cancel(body):
    _body(body, {"id"})
    with _transaction() as (db, now):
        task, _ = _lookup(db, body)
        if task["status"] != "queued":
            raise f.Problem("Only a queued VoiceOS task can be cancelled.")
        task.update(status="cancelled", phase="Cancelled")
        _save(db, task, now)
        return {"id": task["id"]}


def _update(task, body):
    for name, limit in (("phase", 120), ("summary", 3000)):
        if name in body:
            task[name] = _text(body[name], name, limit, optional=True)
    if "revision" in body and (body["revision"] or task["revision"]):
        revision = _revision(body["revision"])
        if task["revision"] and task["revision"] != revision:
            raise f.Problem("The pinned main revision cannot change during a task.")
        task["revision"] = revision
    if "branch" in body and (body["branch"] or task["branch"]):
        branch = _match(body["branch"], r"codex/foundry-[a-z0-9][a-z0-9-]{0,79}", "VoiceOS branch")
        if task["branch"] and task["branch"] != branch:
            raise f.Problem("The assigned branch cannot change during a task.")
        task["branch"] = branch
    for name in ("agents", "checks"):
        if name in body:
            task[name] = _evidence(body[name])
    if "pr_url" in body:
        task["pr_url"] = _match(body["pr_url"], r"(?:https://github\.com/amtronics/VoiceOS/pull/[1-9]\d{0,11})?",
                                "VoiceOS pull request URL")
    if task["pr_url"] and task["mode"] == "verify":
        raise f.Problem("Verification-only tasks cannot open pull requests.")
    if body["action"] == "finish":
        status = body.get("status")
        if status not in FINISH_STATES:
            raise f.Problem("Choose a final VoiceOS task status.")
        if status in ("passed", "review"):
            if not task["revision"] or not task["branch"] or not task["agents"] or not task["checks"]:
                raise f.Problem("Record the pinned branch, agents and checks before completing the task.")
            if any(x["status"] != "passed" for x in task["agents"] + task["checks"]):
                raise f.Problem("All recorded agents and checks must pass.")
            if task.get("profile") and profiles.missing_steps(task["profile"], task["checks"]):
                raise f.Problem("Missing required checks from the pinned VoiceOS profile.")
            reviewers = ["review" in item["name"].casefold() for item in task["agents"]]
            if not any(reviewers) or all(reviewers):
                raise f.Problem("Include a separate independent reviewer alongside the working agents.")
            if (status == "review") != bool(task["pr_url"]):
                raise f.Problem("Review requires a VoiceOS draft pull request. No-change runs use Passed.")
        task.update(status=status, phase=task["phase"] if body.get("phase") else status.capitalize())
    if body["lease"] in json.dumps(task):
        raise f.Problem("Remove private worker data from the task.")


def record_vps_profile(summary, *, reservation=None, report=None):
    """Trusted VPS adapter only. Not an HTTP action."""
    revision = _revision(summary["revision"])
    plan = profiles.validate_summary(summary, revision)
    plan["runner"] = "vps"
    if report is not None:
        stats = report["tests"]
        if (report["revision"] != revision or report["passed"] is not True or report["success"] is not True
                or any(row["status"] != "passed" for row in report["steps"])
                or profiles.missing_steps(plan, report["steps"])
                or any(type(stats[k]) is not int for k in ("passed", "failed", "skipped", "total"))
                or stats["passed"] <= 0 or stats["total"] != stats["passed"] or stats["failed"] or stats["skipped"]):
            raise ValueError("Incomplete baseline evidence.")
        plan["baseline"] = dict(passed=stats["passed"], finished=datetime.fromisoformat(report["finished"]).isoformat(),
                                digest=_match(report["digest"], r"[0-9a-f]{64}", "snapshot"))
    with _transaction() as (db, now):
        old = db.execute("SELECT profile FROM check_profile WHERE id=1 AND revision=?", (revision,)).fetchone()
        if old and "baseline" not in plan:
            prior = json.loads(old[0])
            if prior["fingerprint"] == plan["fingerprint"] and prior.get("baseline"):
                plan["baseline"] = prior["baseline"]
        if reservation is not None:
            task, digest = _lookup(db, reservation)
            lease = _match(reservation.get("lease"), r"[A-Za-z0-9_-]{43}", "reservation")
            if (task["status"] != "running" or task["revision"] != revision or not digest or
                    not secrets.compare_digest(digest, hashlib.sha256(lease.encode("ascii")).hexdigest())):
                raise f.Problem("Expired or invalid VoiceOS reservation.")
            task["profile"] = plan
            _save(db, task, now)
        elif db.execute("SELECT 1 FROM tasks WHERE status='running'").fetchone():
            raise f.Problem("Wait for the active task to finish.")
        db.execute("INSERT OR REPLACE INTO check_profile(id,revision,profile) VALUES(1,?,?)",
                   (revision, json.dumps(plan)))
        db.execute("INSERT OR REPLACE INTO worker(id,last_seen,revision) VALUES(1,?,?)",
                   (_date(now), revision))
    return plan


def worker(body):
    """Trusted adapter only. Do not route via a browser's ordinary dashboard token."""
    if not isinstance(body, dict):
        raise f.Problem("Expected a worker request.")
    action = body.get("action")
    if action == "status":
        _body(body, {"action"})
        return workspace()
    if action not in ("peek", "claim", "heartbeat", "progress", "finish"):
        raise f.Problem("Unknown VoiceOS worker action.")
    fields = {"action", "revision"}
    if action == "claim" or (action == "heartbeat" and "id" not in body):
        fields.add("profile")
    if action not in ("peek", "claim"):
        fields.update(("id", "lease"))
    if action in ("progress", "finish"):
        fields.update(EMPTY)
    if action == "finish":
        fields.add("status")
    _body(body, fields)
    revision = _revision(body["revision"]) if body.get("revision", "") != "" else ""
    plan = None
    if "profile" in body:
        try:
            plan = profiles.validate_summary(body["profile"], revision)
        except ValueError as exc:
            raise f.Problem(str(exc)) from None
    with _transaction() as (db, now):
        if plan:
            db.execute("INSERT OR REPLACE INTO check_profile(id,revision,profile) VALUES(1,?,?)",
                       (revision, json.dumps(plan)))
        db.execute("""INSERT INTO worker(id,last_seen,revision) VALUES(1,?,?)
                      ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen,
                      revision=coalesce(nullif(excluded.revision,''),worker.revision)""",
                   (_date(now), revision))
        if action == "peek":
            counts = dict(db.execute("SELECT status, count(*) FROM tasks GROUP BY status"))
            current = db.execute("SELECT revision FROM worker WHERE id=1").fetchone()[0]
            result = dict(queued=counts.get("queued", 0), running=counts.get("running", 0), revision=current)
            if (current and not result["running"] and not result["queued"] and
                    not db.execute("SELECT 1 FROM check_profile WHERE revision=?", (current,)).fetchone()):
                result["needs_profile"] = True
            return result
        if action == "claim":
            row = db.execute("""SELECT payload FROM tasks WHERE status='queued'
                                AND NOT EXISTS(SELECT 1 FROM tasks WHERE status='running')
                                ORDER BY seq LIMIT 1""").fetchone()
            if not row:
                return {"task": None, "lease": ""}
            task, lease = json.loads(row[0]), secrets.token_urlsafe(32)
            if not plan and revision:
                stored = db.execute("SELECT profile FROM check_profile WHERE revision=?", (revision,)).fetchone()
                if stored:
                    plan = json.loads(stored[0])
            if plan:
                task["profile"] = plan
            task.update(status="running", phase="Claimed", revision=revision)
            _save(db, task, now, secret=lease)
            return {"task": task, "lease": lease}
        if action == "heartbeat" and "id" not in body and "lease" not in body:
            return {"last_seen": _date(now)}
        task, digest = _lookup(db, body)
        lease = _match(body.get("lease"), r"[A-Za-z0-9_-]{43}", "reservation")
        if task["status"] != "running" or not digest or not secrets.compare_digest(
                digest, hashlib.sha256(lease.encode("ascii")).hexdigest()):
            raise f.Problem("Expired or invalid VoiceOS reservation.")
        if action != "heartbeat":
            _update(task, body)
        _save(db, task, now)
        return {"id": task["id"], "status": task["status"]}
