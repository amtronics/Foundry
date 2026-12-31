"""Single-owner repository intake. Only the trusted host can contact GitHub.

The dashboard submits a canonical slug. The isolated worker receives only a
shallow Git pack and safe metadata. The queue and the published project share
the factory lock, which is never held during a network request.
"""
import base64
import json
import re
import secrets
import tempfile
import time
from pathlib import Path

import check_profiles
import factory as f
import project_tasks
import repo_handoff
import repository as repo


OWNER = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?"
URL = re.compile(r"https://github\.com/(" + OWNER + r")/([A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}?)(?:\.git)?/?",
                 re.ASCII | re.I)
INVALID = "Paste a repository link like https://github.com/owner/project without credentials or extra paths."
UNAVAILABLE = "Foundry could not import this checkout. Check the repository and retry."
LEASE = 600
LIMIT = 32


def parse(value):
    match = URL.fullmatch(value.strip()) if isinstance(value, str) and len(value) <= 256 else None
    if not match or match[2].lower() in (".", "..", ".git", "project.json"):
        raise f.Problem(INVALID)
    return match[1] + "/" + match[2]


def _read():
    path = f.PROJECTS / ".imports.json"
    if path.is_symlink():
        raise f.Problem("Invalid import queue.")
    return json.loads(path.read_bytes()) if path.exists() else []


def _save(items):
    # Recent successes let an open dialog follow the transition to its board.
    keep = {r["id"] for r in [r for r in items if r["status"] == "ready"][-LIMIT:]}
    items = [r for r in items if r["status"] != "ready" or r["id"] in keep]
    f.atomic(f.PROJECTS / ".imports.json", json.dumps(items).encode())


def _public(row):
    return {k: row[k] for k in ("id", "slug", "status", "project", "message")}


def rows():
    return [_public(r) for r in reversed(_read())]


def _existing(slug):
    if slug.lower() == check_profiles.VOICE_SLUG.lower():
        return project_tasks.CONNECTED
    for path in f.PROJECTS.iterdir():
        if (f.SLUG.fullmatch(path.name) and not path.is_symlink() and (path / "project.json").is_file()
                and f.load(path.name).get("repository", {}).get("slug", "").lower() == slug.lower()):
            return path.name
    return ""


def enqueue(body):
    """Called under f.locked. Duplicate submissions share a single job or board."""
    if set(body) != {"url"}:
        raise f.Problem(INVALID)
    slug = parse(body["url"])
    key = _existing(slug)
    if key:
        return dict(id="existing-" + key, slug=slug, status="ready", project=key, message="")
    items = _read()
    for row in items:
        if row["slug"].lower() == slug.lower() and row["status"] in ("queued", "running"):
            return _public(row)
    items = [r for r in items if r["slug"].lower() != slug.lower()]
    if sum(r["status"] != "ready" for r in items) >= LIMIT:
        raise f.Problem("Wait for an import to finish or dismiss a failed import first.")
    row = dict(id="import-" + secrets.token_hex(12), slug=slug, status="queued", project="",
               message="Waiting for the background worker.")
    _save(items + [row])
    return _public(row)


def dismiss(body):
    if set(body) != {"id"} or not isinstance(body["id"], str):
        raise f.Problem("Expected an import ID.")
    items = _read()
    row = next((r for r in items if r["id"] == body["id"] and r["status"] == "failed"), None)
    if not row:
        raise f.Problem("Only failed imports can be dismissed.")
    items.remove(row)
    _save(items)
    return {"id": row["id"]}


def _claim():
    with f.locked():
        items = _read()
        for row in items:
            if row["status"] == "queued" or row["status"] == "running" and row["until"] <= time.time():
                key = _existing(row["slug"])
                if key:
                    row.update(status="ready", project=key, message="")
                    row.pop("until", None)
                    row.pop("lease", None)
                    _save(items)
                    continue
                row.update(status="running", lease=secrets.token_hex(16), until=time.time() + LEASE,
                           message="Reading the default branch and detecting checks.")
                _save(items)
                return row


def _key(slug):
    owner, name = slug.split("/")
    for value in (name, owner + "-" + name):
        base = re.sub("[^a-z0-9]+", "-", value.lower())[:64].strip("-")
        if base and not (f.PROJECTS / base).exists() and not (f.PROJECTS / base).is_symlink():
            return base
    return "repo-" + secrets.token_hex(10)


def _prepare(tmp, slug, response):
    """Build a clean checkout away from the visible project list, with no host git config."""
    if not isinstance(response, dict):
        raise f.Problem(UNAVAILABLE)
    if "error" in response:
        # The host adapter returns only fixed user-facing error strings.
        raise f.Problem(f.clean(response["error"], "import error", 300))
    source, pin, branch = response["slug"], response["commit"], response["base"]
    if (source.lower() != slug.lower() or not check_profiles.REV.fullmatch(pin)
            or len(response["pack"]) > 96 * 1024 * 1024):
        raise f.Problem(UNAVAILABLE)
    config = dict(slug=source, base=branch, mode="maintain", profile="node", commit=pin)
    repo.validate_config(config)
    data = base64.b64decode(response["pack"], validate=True)
    if not data.startswith(b"PACK") or len(data) > 68 * 1024 * 1024:
        raise f.Problem(UNAVAILABLE)
    root = tmp / "prepared"
    root.mkdir(mode=0o700)
    checkout = root / source.split("/")[1]
    checkout.mkdir(mode=0o700)
    repo.git(checkout, "init", "--template=", "-b", branch)
    repo_handoff._git(checkout, "index-pack", "--stdin", data=data)
    (checkout / ".git/shallow").write_text(pin + "\n", encoding="ascii")
    repo.git(checkout, "remote", "add", "-t", branch, "origin", repo.url(config))
    for ref in ("refs/remotes/origin/", "refs/heads/"):
        repo.git(checkout, "update-ref", ref + branch, pin)
    repo.git(checkout, "fsck", "--full", "--no-progress")
    # Inspect all committed paths before Git materializes the working files.
    if not 0 < len(repo.baseline(checkout)) <= 5000:
        raise f.Problem("Expected a repository containing between 1 and 5,000 files.")
    repo.git(checkout, "read-tree", "-u", "--reset", "HEAD")
    repo.git(checkout, "branch", "--set-upstream-to=origin/" + branch, branch)
    if repo.ref(checkout, "HEAD") != pin or repo.git(checkout, "status", "--porcelain"):
        raise f.Problem("The repository did not produce a clean checkout.")
    return root, config


def _publish(root, config):
    slug = config["slug"]
    key = _key(slug)
    name = " ".join(w[:1].upper() + w[1:] for w in re.split(r"[_-]+", slug.split("/")[1]) if w)
    name = (name or slug.split("/")[1])[:72]
    dest = f.folder(key)
    if dest.exists():
        raise f.Problem("Project name already in use. Try again.")
    root.rename(dest)
    try:
        # Worktrees contain absolute Git pointers and must be created at their final location.
        tag = "foundry-" + secrets.token_hex(6)
        repo.new_tree(dict(id=key, repository=config), tag)
        repo.register(name, key, slug, "maintain", "auto", "Maintain the GitHub repository " + slug + ".",
                      base=config["base"], existing=tag, hold=True, dashboard=True)
    except BaseException:
        if not (dest / "project.json").exists():
            dest.rename(root)
        raise
    return key


def _finish(job, staged=None, error=""):
    with f.locked():
        items = _read()
        row = next((r for r in items if r["id"] == job["id"] and r.get("lease") == job["lease"]), None)
        if not row:
            return
        key = _existing(row["slug"])
        if not key and staged:
            key = _publish(*staged)
        row.update(status="ready" if key else "failed", project=key, message="" if key else error)
        del row["lease"], row["until"]
        _save(items)


def tick(fetch, post):
    """Process at most one request per scheduler turn. Never start an agent or a deployment."""
    job = _claim()
    if not job:
        return False
    post("Running · importing a GitHub project")
    try:
        response = fetch(job["slug"])
        with tempfile.TemporaryDirectory(dir=f.PROJECTS, prefix=".import-") as tmp:
            staged = _prepare(Path(tmp), job["slug"], response)
            _finish(job, staged)
    except f.Problem as exc:
        _finish(job, error=str(exc)[:350])
    except (ValueError, KeyError, TypeError, AttributeError, OSError, RuntimeError, RecursionError):
        _finish(job, error=UNAVAILABLE)
    return True
