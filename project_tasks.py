"""Project-level requests. All mutations share the factory's directory lock.

Each request follows a run, not a single role assignment. Verification is a
separate read-only job and never replaces an approval or resumes a held run.
The connected repository retains its own storage and worker trust boundary.
"""
from datetime import datetime, timedelta, timezone
import secrets
import uuid

import crew
import factory as f

CONNECTED = "@voiceos"  # outside the factory project ID namespace
LIVE = ("queued", "running", "paused")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def pending_build(p):
    """Project creation and change requests also submit a first-class queue item."""
    if p.get("run") or p["stage"] != "queued":
        return None
    feedback = p.get("feedback", [])
    first = p["events"][0]["time"]
    created = next((e["time"] for e in reversed(p["events"]) if e["text"] == "Changes requested"), first)
    repo = p.get("repository", {})
    key = f.digest({"build": (first + "/" + str(len(feedback))).encode()})[:16]
    return dict(id="build-" + key, title=("Requested changes" if feedback else "Initial build") + " · " + p["name"],
                brief=feedback[-1] if feedback else p["brief"], mode=repo.get("mode", "maintain" if feedback else "create"),
                status="queued", phase="Waiting for the worker", created=created, updated=created)


def change(body, *, cancel=False):
    import voiceos
    fields = {"project", "id"} if cancel else {"project", "title", "brief", "mode", "request_id"}
    if set(body) != fields:
        raise f.Problem("Unexpected task request fields.")
    key = body["project"]
    data = {k: v for k, v in body.items() if k != "project"}
    if key == CONNECTED:
        return (voiceos.cancel if cancel else voiceos.create)(data)
    p = f.load(key)
    f.require_checks(p)
    records = p.setdefault("requests", [])
    if cancel:
        initial = pending_build(p)
        if initial and initial["id"] == data["id"]:
            initial.update(status="cancelled", phase="Cancelled", updated=now())
            p.setdefault("task_history", []).append(initial)
            f.record(p, "idle", "Task cancelled · " + initial["title"])
            return {"id": initial["id"]}
        task = next((r for r in records if r["id"] == data["id"]), None)
        if not task or task["status"] != "queued":
            raise f.Problem("Only a queued task in this project can be cancelled.")
        task.update(status="cancelled", phase="Cancelled", updated=now())
        f.record(p, p["stage"], "Task cancelled · " + task["title"])
        return {"id": task["id"]}
    title = voiceos._text(data["title"], "title", 100)
    brief = voiceos._text(data["brief"], "brief", 4000)
    if data["mode"] not in ("maintain", "extend", "verify"):
        raise f.Problem("Choose a task mode.")
    try:
        request = str(uuid.UUID(str(data["request_id"])))
    except ValueError:
        raise f.Problem("A unique request ID is required.") from None
    for row in records:
        if row["request_id"] == request:
            if (row["title"], row["brief"], row["mode"]) != (title, brief, data["mode"]):
                raise f.Problem("This request ID already belongs to another task.")
            return {"id": row["id"]}
    entry = _request(title, brief, data["mode"], request)
    records.append(entry)
    f.record(p, p["stage"], "Task queued · " + title)
    return {"id": entry["id"]}


def _request(title, brief, mode, request):
    stamp = now()
    entry = dict(id="task-" + secrets.token_hex(8), title=title, brief=brief, request_id=request,
                 mode=mode, status="queued", phase="Queued", created=stamp, updated=stamp)
    return entry


def initial_verification(p):
    """Save the first check in the same atomic write as the new repository."""
    p["requests"] = [_request("Initial repository verification",
                              "Run the detected checks on the imported commit without editing files.",
                              "verify", str(uuid.uuid4()))]


def _checks(check):
    if not check:
        return []
    good = check.get("passed") is True
    summary = (_passed(check["count"]) if good
               else str(check.get("log") or "Checks failed")[-1000:])
    rows = [dict(name="Automated tests", status="passed" if good else "failed", summary=summary)]
    rows.extend(dict(name=s["name"], status=s["status"], summary=s.get("summary", ""))
                for s in check.get("steps", []))
    rows.extend(dict(name="Separate check", status="skipped", summary=s) for s in check.get("skipped", []))
    return rows


def _passed(number):
    return f"{number} {'test' if number == 1 else 'tests'} passed"


def _run_row(p, run, *, archived=False):
    repo = p.get("repository", {})
    meta = run.get("request") or run.get("build") or {}
    state = run["state"]
    status = {"active": "running", "superseded": "superseded", "released": "completed"}.get(state, state)
    tasks = run["tasks"]
    phase = next((t["title"] for k in ("claimed", "ready") for t in tasks if t["state"] == k), "")
    stamp = run["events"][-1]["time"] if run["events"] else p["updated"]
    check = None if archived else p.get("check")
    pr = {} if archived else p.get("pull_request") or {}
    if state == "review" and pr.get("state") == "empty":
        status = "passed"
    if state == "review" and pr.get("state") in ("closed", "diverged"):
        status = "closed" if pr["state"] == "closed" else "blocked"
    summary = run.get("reason") or ("" if archived else p.get("review", ""))
    if not summary and check and check.get("passed"):
        summary = _passed(check["count"]) + "."
    roles = [dict(name=t["title"], status={"done": "passed", "claimed": "running",
                  "blocked": "blocked"}.get(t["state"], "pending"), summary=t.get("note", ""))
             for t in tasks if t["id"] != "verify"]
    return dict(id=meta.get("id", "run-" + run["id"]), run=run["id"],
                title=meta.get("title") or ("Initial build" if not archived else "Previous run") + " · " + p["name"],
                brief=meta.get("brief") or p["brief"], mode=meta.get("mode", repo.get("mode", "create")),
                status=status, phase=phase if status == "running" and phase else status.capitalize(),
                created=meta.get("created") or (run["events"][0]["time"] if run["events"] else stamp),
                updated=stamp, agents=roles, checks=_checks(check), summary=summary,
                count=check.get("count") if check else None, revision=repo.get("commit", ""),
                verified_snapshot=check.get("revision", "") if check and check.get("passed") else "",
                branch=repo.get("branch", "") if not archived else "", pr_url=pr.get("url", ""))


def held_registration(p):
    run = p.get("run") or {}
    return (p["template"] == "repository" and run.get("state") == "paused" and not run["used"]
            and not run.get("request") and not run.get("build") and not p.get("pull_request"))


def _baseline(p):
    check, repo = p["check"], p.get("repository", {})
    event = next((e for e in reversed(p["events"]) if "tests passed" in e["text"]), p["events"][0])
    return dict(id="baseline-" + check["revision"][:16], title="Initial verification",
                brief="Check the registered project without changing its files.", mode="verify",
                status="passed" if check["passed"] else "failed", phase="Verification",
                created=event["time"], updated=event["time"], summary=_passed(check["count"]) + ".",
                checks=_checks(check), count=check["count"], revision=repo.get("commit", ""),
                branch=repo.get("branch", ""))


def archive(p):
    """Freeze the evidence before crew.archive revokes leases and resets the graph."""
    run = p.get("run")
    if not run:
        return
    if held_registration(p):
        if (p.get("check") or {}).get("revision"):
            p.setdefault("task_history", []).append(_baseline(p))
        run["registration_only"] = True
    else:
        row = _run_row(p, crew.public(run))
        if row["status"] in LIVE:
            row.update(status="superseded", phase="Superseded", updated=now())
        p.setdefault("task_history", []).append(row)


def board(p):
    """Project view for the dashboard. Never expose leases or idempotency tokens."""
    saved = list(p.get("task_history", []))
    known = {t["run"] for t in saved if "run" in t}
    for old in p.get("history", []):
        if old["id"] not in known and not old.get("registration_only"):
            saved.append(_run_row(p, old, archived=True))
    run = p.get("run")
    if run and not held_registration(p):
        saved.append(_run_row(p, crew.public(run)))
    elif p.get("check") and p["check"].get("revision"):
        saved.append(_baseline(p))
    elif initial := pending_build(p):
        saved.append(initial)
    for record in p.get("requests", []):
        if record["status"] == "assigned":
            continue
        row = {k: v for k, v in record.items() if k not in ("request_id", "until", "snapshot")}
        if record["status"] == "passed" and record["mode"] == "verify" and record.get("snapshot"):
            row["verified_snapshot"] = record["snapshot"]
        saved.append(row)
    return sorted(saved, key=lambda row: row["updated"], reverse=True)


def saved_diff(p, task_id):
    """Archived, reviewed worktrees remain accessible only at the tested bytes."""
    import repository
    import repo_handoff
    row = next((t for t in p.get("task_history", []) if t["id"] == task_id), None)
    if (p["template"] != "repository" or not row or not row.get("verified_snapshot")
            or not row.get("branch", "").startswith("codex/") or
            (not p["repository"].get("by_commit") and row["revision"] != p["repository"]["commit"])):
        raise f.Problem("No reviewed worktree is available for this task.")
    worker = row["branch"].removeprefix("codex/")
    repo = dict(p["repository"], branch=row["branch"], commit=row["revision"])
    prior = dict(p, repository=repo)
    repo["workdir"] = str(repository.directory(prior, worker))
    files = repository.snapshot(prior)
    if f.digest(files) != row["verified_snapshot"]:
        raise f.Problem("The saved source has changed since review.")
    patch = repo_handoff.diff(prior, files)
    if len(patch) > 1_000_000:
        raise f.Problem("Large diff. Inspect the saved worktree in Codex.")
    return dict(text=patch, revision=row["verified_snapshot"])


def next_request(p):
    """FIFO. An explicit operator pause of in-progress work is authoritative."""
    if (p.get("repository", {}).get("by_commit") and
            (p.get("pull_request") or {}).get("state") == "pending"):
        return None
    run = p.get("run") or {}
    if (run.get("state") == "active" or (run.get("state") == "paused" and not held_registration(p))
            or not run and p["stage"] == "queued"):
        return None
    for item in p.get("requests", []):
        if item["status"] == "running":
            return item if item["until"] <= now() else None
        if item["status"] == "queued":
            return item
    return None


def _end(p, item, status, message):
    item.update(status=status, phase=status.capitalize(), summary=message, updated=now())
    item.pop("until", None)
    f.record(p, p["stage"], "Task " + status + " · " + item["title"])


def start(p, item):
    """Start a requested run in one project.json write. Called under f.locked()."""
    if item["status"] == "running":
        _end(p, item, "blocked", "Verification was interrupted. Retry to check the current source.")
        return None
    view = f.status(p)
    if view.get("error") or not view.get("revision"):
        _end(p, item, "blocked", view.get("error") or "Check the project files.")
        return None
    if item["mode"] == "verify":
        repo = p.get("repository", {})
        item.update(status="running", phase="Verification", updated=now(), snapshot=view["revision"],
                    revision=repo.get("commit", ""), branch=repo.get("branch", ""),
                    until=(datetime.now(timezone.utc) + timedelta(minutes=55)).isoformat())
        f.record(p, p["stage"], "Checking · " + item["title"])
        return "verify"
    if p["template"] == "repository":
        import repository
        # Always use a separate worktree. Previous proposals and the primary
        # checkout remain intact, even when the last request was blocked.
        branch = "foundry-" + item["id"]
        try:
            directory = repository.new_tree(p, branch)
        except (OSError, ValueError):
            _end(p, item, "blocked", "Could not prepare a clean worktree at the registered revision.")
            return None
    crew.archive(p)
    if p["template"] == "repository":
        p["repository"].update(mode=item["mode"], branch="codex/" + branch, workdir=str(directory))
        p.pop("pull_request", None)
    p.update(check=None, plan="", review="")
    p["feedback"].append(item["brief"])
    p["queued_feedback_start"] = len(p["feedback"]) - 1
    run = p["run"] = crew.make_run(crew.settings({}), p)
    p.pop("queued_feedback_start")
    run["request"] = {k: item[k] for k in ("id", "title", "brief", "mode", "created")}
    item.update(status="assigned", run=run["id"])
    crew.save(p, "Started · " + item["title"])
    return "run" if run["state"] == "active" else None


def verify(p, request_id):
    """Run outside the lock. Only the installed isolated adapter may run tests."""
    try:
        check = f.check_files(p)
        error = ""
    except (OSError, ValueError, RuntimeError) as exc:
        check, error = None, str(exc)[-1000:]
    with f.locked():
        current = f.load(p["id"])
        item = next((i for i in current.get("requests", []) if i["id"] == request_id), None)
        if not item or item["status"] != "running":
            return
        if (now() >= item["until"] or f.status(current)["revision"] != item["snapshot"]
                or check and check["revision"] != item["snapshot"]):
            _end(current, item, "blocked", "Source or reservation changed. Verify the project again.")
        elif not check or not check.get("passed") or not check.get("count"):
            _end(current, item, "failed", error or "No passing test results.")
        else:
            item.update(count=check["count"], checks=_checks(check))
            _end(current, item, "passed", _passed(check["count"]) + ". No files changed.")
