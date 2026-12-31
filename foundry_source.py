"""Maintain Foundry from GitHub without ever editing the running factory.

The web project used for the dashboard redesign keeps its ID and history.
Only trusted coordination code reads the queue. Each GitHub revision gets a
separate primary clone so older task worktrees can still serve their diffs.
"""
from pathlib import Path
import re
import secrets
import tempfile
import time
import uuid

import check_profiles as profiles
import crew
import factory as f
import github_review
import pr_status
import project_imports
import project_tasks
import repo_checks
import repository

KEY = "foundry-dashboard"
SLUG = profiles.FOUNDRY_SLUG
BRIEF = ("Maintain Foundry in amtronics/Foundry. Start each new task from GitHub main. "
         "Use isolated tests and disposable data. Send reviewed changes to a draft pull request. "
         "Keep deployment, the active workspace and credentials out of the proposed change.")
TOPIC = re.compile(r"codex/foundry-task-[0-9a-f]{16}")
PRIVATE = {"projects", "sessions", "secrets", "credentials", "node_modules", "state", "backups",
           "credentials.json", "auth.json", "session.json", "id_rsa", "id_ed25519", "foundry-access.md"}
SENSITIVE = re.compile(rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|github_pat_[a-zA-Z0-9_]{25,}"
                       rb"|gh[pousr]_[a-zA-Z0-9]{28,}|sk-[a-zA-Z0-9_-]{32,}"
                       rb"|https?://[^\s/]+:[^\s/]+@github\.com/")


def connected(p):
    r = p.get("repository") or {}
    return (p.get("id") == KEY and p.get("template") == "repository" and
            r.get("slug") == SLUG and r.get("base") == "main" and r.get("by_commit") is True
            and r.get("profile") == "foundry")


def public_changes(p, files, entries):
    """Run before the first public blob upload, even for manual PR retries."""
    r = p["repository"]
    if not connected(p) or not TOPIC.fullmatch(r["branch"]):
        raise f.Problem("Expected a Foundry task branch on the registered main checkout.")
    for entry in entries:
        name = entry["path"]
        path = name.casefold()
        data = files.get(name, b"")
        if (not repository.editable(name) or PRIVATE.intersection(path.split("/"))
                or path.endswith((".zip", ".tar", ".gz", ".db", ".sqlite", ".sqlite3", ".log", ".pack"))
                or len(data) > 2 * 1024 * 1024 or SENSITIVE.search(data)):
            raise f.Problem("A private path, credential pattern or oversized file prevents publication.")


def _checkout(prepared):
    """Attach validated Git objects at their permanent location. Never reset an existing tree."""
    root, config = prepared
    if config["slug"] != SLUG or config["base"] != "main":
        raise f.Problem("Unexpected Foundry GitHub destination.")
    pin = config["commit"]
    sha, inputs = profiles.inspect_git(root / "Foundry", pin)
    plan = profiles.require_ready(profiles.analyse(SLUG, sha, inputs))
    if sha != pin or plan["profile"] != "foundry":
        raise f.Problem("The checkout does not match the Foundry revision.")
    r = dict(config, by_commit=True, split=False, postgres=False, profile="foundry",
             check_profile=profiles.public_plan(plan))
    p = dict(id=KEY, template="repository", repository=r)
    target = repository.checkout_root(p)
    target.parent.mkdir(exist_ok=True)
    if not target.exists():
        root.rename(target)
    checkout = repository.primary(p)
    if (repository.ref(checkout, "HEAD") != pin or repository.ref(checkout, "origin/main") != pin
            or repository.git(checkout, "status", "--porcelain", "--untracked-files=all")):
        raise f.Problem("The pinned Foundry checkout changed. Inspect it before continuing.")
    tag = "baseline-" + secrets.token_hex(6)
    directory = repository.new_tree(p, tag)
    r.update(branch="codex/" + tag, workdir=str(directory))
    files, changes = repository.snapshot(p, details=True)
    repo_checks.validate(p, files)
    if changes:
        raise f.Problem("The new Foundry worktree is not clean.")
    return r


def _replace_base(p, config):
    if p.get("run"):
        crew.archive(p)
    p.update(name="Foundry", template="repository", brief=BRIEF, repository=config,
             plan="", check=None, review="", run=None)
    p.pop("pull_request", None)
    p.pop("queued_feedback_start", None)


def adopt(response, expected_source, expected_commit):
    """One-time conversion. The original app directory and task IDs are retained."""
    if response.get("commit") != expected_commit:
        raise f.Problem("Foundry main moved before registration.")
    with tempfile.TemporaryDirectory(dir=f.PROJECTS, prefix=".foundry-import-") as tmp:
        prepared = project_imports._prepare(Path(tmp), SLUG, response)
        with f.locked():
            p = f.load(KEY)
            if (p.get("template") != "web" or p.get("stage") != "review" or
                    (p.get("run") or {}).get("state") != "review" or not (p.get("check") or {}).get("passed")
                    or p["check"]["revision"] != expected_source or f.status(p)["revision"] != expected_source
                    or p["releases"] or any(t.get("status") in project_tasks.LIVE for t in p.get("requests", []))
                    or project_imports._existing(SLUG)):
                raise f.Problem("The source project, queue or existing GitHub registration changed.")
            config = _checkout(prepared)
            _replace_base(p, config)
            p.setdefault("requests", []).append(project_tasks._request(
                "Verify Foundry on GitHub main", "Run Foundry’s isolated app, worker and dashboard checks.",
                "verify", str(uuid.uuid4())))
            return f.record(p, "idle", "Connected amtronics/Foundry main at " + config["commit"][:12])


def _waiting(request_id):
    p = f.load(KEY)
    item = project_tasks.next_request(p)
    if not connected(p) or not item or item["id"] != request_id or item["status"] != "queued":
        return None
    return p


def refresh(request_id, transport, fetch):
    """Check main once per new request, outside the queue lock. Never change an active run."""
    try:
        with f.locked():
            p = _waiting(request_id)
            if not p:
                return False
            previous = p["repository"]["commit"]
        remote = transport(SLUG, "git/ref/heads/main")
        pin = remote["object"]["sha"]
        if (remote["ref"] != "refs/heads/main" or remote["object"]["type"] != "commit"
                or not profiles.REV.fullmatch(pin)):
            raise f.Problem("The Foundry main reference could not be verified.")
        if pin == previous:
            return True
        response = fetch(SLUG)
        if response.get("commit") != pin:
            raise f.Problem("GitHub main changed during the import.")
        with tempfile.TemporaryDirectory(dir=f.PROJECTS, prefix=".foundry-pin-") as tmp:
            prepared = project_imports._prepare(Path(tmp), SLUG, response)
            with f.locked():
                p = _waiting(request_id)
                if not p or p["repository"]["commit"] != previous:
                    return False
                if f.status(p).get("error"):
                    raise f.Problem("Inspect the current Foundry worktree before changing revisions.")
                config = _checkout(prepared)
                _replace_base(p, config)
                f.record(p, "idle", "Pinned Foundry main at " + pin[:12])
        return True
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError):
        with f.locked():
            p = _waiting(request_id)
            if p:
                project_tasks._end(p, project_tasks.next_request(p), "blocked",
                                   "Could not verify GitHub main. Check repository access and retry the task.")
        return False


def reconcile(transport):
    """Deliver the verified draft before the next queued item can archive it."""
    with f.locked():
        if not (f.folder(KEY) / "project.json").is_file():
            return False
        p = f.load(KEY)
        if not connected(p) or p["stage"] != "review":
            return False
        ticket = p.get("pull_request") or {}
    if ticket.get("state") in ("open", "closed", "diverged"):
        pr_status.sweep(only=KEY, transport=transport)
        return False
    if ticket.get("state") not in ("pending", "blocked"):
        return False
    if ticket.get("state") == "blocked" and (ticket.get("attempts", 0) >= 3 or
                                             ticket.get("retry_after", 0) > time.time()):
        return False
    try:
        github_review.sync(KEY, ticket["run"], transport=transport)
    except f.Problem:
        with f.locked():
            latest = f.load(KEY)
            current = latest.get("pull_request") or {}
            if (current.get("run") == ticket.get("run") and current.get("state") in ("pending", "blocked")
                    and current.get("revision") == ticket.get("revision")):
                attempt = ticket.get("attempts", 0) + 1
                current.update(state="blocked", attempts=attempt, retry_after=int(time.time()) + 60 * attempt)
                current.setdefault("reason", "Recheck the local review and the GitHub branch.")
                f.record(latest, "review", "Draft delivery paused. Review the GitHub handoff status.")
        return False
    return True
