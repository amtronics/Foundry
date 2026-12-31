"""Observe tracked GitHub reviews. Only an exact head merged into its target completes work."""
import argparse
from datetime import datetime, timezone
import json
import re
import sys
import time

import crew
import factory as f
import github_review
import repo_handoff


COOLDOWN = 120
TIMEOUT = 8
SHA = re.compile("[0-9a-f]{40}")
ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError)


def _path(key):
    # Poll bookkeeping must not change the project version or its ordering.
    return f.folder(key) / ".pr-status.json"


def _identity(ticket):
    return [ticket.get(k) for k in ("url", "head", "revision", "run")]


def _read(p):
    try:
        path = _path(p["id"])
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return {}
        data = json.loads(path.read_bytes())
        if data["identity"] == _identity(p["pull_request"]):
            return data
    except ERRORS:
        pass
    return {}


def observation(p):
    """Return the last observation of this exact review without exposing poll coordination."""
    data = _read(p)
    if data.get("checked_at"):
        return dict(checked_at=data["checked_at"], error=data.get("error", ""))
    return {}


def _candidate(p):
    return (p["template"] == "repository" and p["stage"] == "review" and
            (p.get("run") or {}).get("state") == "review" and
            (p.get("pull_request") or {}).get("state") in ("open", "closed", "diverged"))


def _checked(key):
    p = f.load(key)
    if not _candidate(p):
        return None
    ticket, repo = p["pull_request"], p["repository"]
    number = ticket["number"]
    if (type(number) is not int or number < 1 or not SHA.fullmatch(ticket["head"])
            or not SHA.fullmatch(ticket["tree"]) or ticket["head"] == repo["commit"]
            or ticket["branch"] != repo["branch"] or ticket["revision"] != p["check"]["revision"]
            or ticket["url"] != f"https://github.com/{repo['slug']}/pull/{number}"):
        raise f.Problem("Invalid saved GitHub review.")
    # Reuse publication's checks on the pinned worktree, reviewed bytes, tests and handoffs.
    return github_review._checked(key, ticket["run"])


def _date(value):
    if not isinstance(value, str) or datetime.fromisoformat(value).tzinfo is None:
        raise f.Problem("Invalid GitHub timestamp.")
    return value


def _update(p, remote):
    ticket, repo = p["pull_request"], p["repository"]
    head, base = remote["head"], remote["base"]
    # The base SHA naturally advances when merged. Match the target repo and ref instead.
    if (type(remote["number"]) is not int or remote["number"] != ticket["number"]
            or remote["html_url"] != ticket["url"] or base["repo"]["full_name"] != repo["slug"]
            or base["ref"] != repo["base"] or head["repo"]["full_name"] != repo["slug"]
            or head["ref"] != ticket["branch"] or not SHA.fullmatch(head["sha"])):
        raise f.Problem("GitHub review identity changed.")
    state = remote["state"]
    if (state not in ("open", "closed") or type(remote["draft"]) is not bool
            or type(remote["merged"]) is not bool or (remote["merged"] and state != "closed")
            or (not remote["merged"] and remote.get("merged_at"))):
        raise f.Problem("Inconsistent GitHub status.")
    new = dict(ticket, draft=remote["draft"], state=state)
    for field in ("remote_state", "remote_head", "closed_at", "merged_at", "merge_commit_sha"):
        new.pop(field, None)
    if head["sha"] != ticket["head"]:
        new.update(state="diverged", remote_state="merged" if remote["merged"] else state,
                   remote_head=head["sha"])
    elif remote["merged"]:
        if not SHA.fullmatch(remote["merge_commit_sha"]):
            raise f.Problem("Missing merge commit.")
        new.update(state="merged", merged_at=_date(remote["merged_at"]),
                   merge_commit_sha=remote["merge_commit_sha"])
    elif state == "closed" and remote.get("closed_at"):
        new["closed_at"] = _date(remote["closed_at"])
    return new


def _save(p, new):
    if new == p["pull_request"]:
        return
    p["pull_request"] = new
    label = {"merged": "merged. Change completed", "closed": "closed without merging",
             "open": "is a draft" if new["draft"] else "is ready for review",
             "diverged": "has a different head. The reviewed change remains unconfirmed"}[new["state"]]
    message = f"GitHub PR #{new['number']} {label}"
    if new["state"] == "merged":
        p["run"].update(state="completed", reason="")
    crew.event(p["run"], message)
    f.record(p, p["run"]["state"], message)


def _last_attempt(p, background):
    try:
        stamp = _read(p)
        # A restored Cloud preview may have less GitHub access than the scheduled
        # coordinator. A failed background check must never starve that coordinator.
        if not background and stamp.get("background_failed"):
            return 0
        return datetime.fromisoformat(stamp["started_at"]).timestamp()
    except (*ERRORS, OverflowError):
        return 0


def _poll(key, force, background, transport=None):
    with f.locked():
        current = _checked(key)
        if not current:
            return None
        p, version = current
        ticket = p["pull_request"]
        if not force and 0 <= time.time() - _last_attempt(p, background) < COOLDOWN:
            return None
        stamp = dict(identity=_identity(ticket), started_at=datetime.now(timezone.utc).isoformat(),
                     **observation(p))
        f.atomic(_path(key), json.dumps(stamp).encode())

    # Only a GET of this already-tracked PR. Never wait for GitHub under the queue lock.
    error = ""
    try:
        remote = (transport or repo_handoff._github)(p["repository"]["slug"], f"pulls/{ticket['number']}", timeout=TIMEOUT)
        new = _update(p, remote)
    except ERRORS:
        error = "Could not verify this PR on GitHub. Foundry will retry automatically."

    with f.locked():
        current = _checked(key)
        if not current or current[1] != version or _read(current[0]) != stamp:
            return None  # Concurrent review, edit, or newer poll. Discard this response.
        p = current[0]
        if not error:
            _save(p, new)
        stamp.update(checked_at=datetime.now(timezone.utc).isoformat(), error=error,
                     background_failed=bool(background and error))
        f.atomic(_path(key), json.dumps(stamp).encode())
        return dict(project=key, stage=p["stage"], state=p["pull_request"]["state"],
                    draft=p["pull_request"]["draft"], url=ticket["url"], error=error)


def sweep(only=None, *, force=False, limit=8, background=False, transport=None):
    """Poll the oldest due reviews first. Call outside f.locked(). No reservations are needed."""
    results, due = [], []
    try:
        with f.locked():
            keys = [only] if only is not None else [path.name for path in f.PROJECTS.iterdir()
                    if f.SLUG.fullmatch(path.name) and not path.is_symlink() and (path / "project.json").is_file()]
            for key in keys:
                try:
                    p = f.load(key)
                    if _candidate(p):
                        last = _last_attempt(p, background)
                        if force or not 0 <= time.time() - last < COOLDOWN:
                            due.append((last, key))
                except ERRORS:
                    results.append(dict(project=key, error="Cannot read this project."))
    except ERRORS:
        return [dict(error="Cannot read the project queue.")]
    deadline = time.monotonic() + 15
    for _, key in sorted(due):
        if not force and (limit <= 0 or time.monotonic() >= deadline):
            break
        try:
            result = _poll(key, force, background, transport)
            if result:
                results.append(result)
                limit -= 1
        except ERRORS:
            results.append(dict(project=key, error="Cannot verify the local review. Check the worktree and metadata."))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?")
    results = sweep(parser.parse_args().project, force=True)
    print(json.dumps(results, indent=2))
    if any(item.get("error") for item in results):
        sys.exit(1)
