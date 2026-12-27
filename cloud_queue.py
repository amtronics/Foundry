"""Pick one Foundry project per scheduled Codex run and record the outcome."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import sys

import crew
import factory as f


def now():
    return datetime.now(timezone.utc)


def logpath():
    return f.PROJECTS.parent / ".cloud" / "queue.json"


def read():
    path = logpath()
    return json.loads(path.read_text()) if path.exists() else {"current": None, "recent": []}


def write(data):
    path = logpath()
    path.parent.mkdir(exist_ok=True)
    f.atomic(path, (json.dumps(data, indent=2) + "\n").encode())


def receipt(p, outcome):
    run = p["run"]
    result = dict(project=p["id"], run=run["id"], state=run["state"], stage=p["stage"],
                outcome=outcome, attempts=run["used"], time=now().isoformat(),
                revision=p["revision"], tests=(p["check"] or {}).get("count", 0))
    if p["template"] == "repository":
        check = p["check"] or {}
        result.update(repository=p["repository"]["slug"], commit=p["repository"]["commit"],
                      workers=[t["owner"] for t in run["tasks"] if t["state"] == "done" and t["id"] != "verify"],
                      verified=bool(check.get("passed") and check.get("revision") == p["revision"]),
                      skipped=check.get("skipped", []))
    return result


def begin(only=None):
    data = read()
    current = data["current"]
    if current and datetime.fromisoformat(current["expires"]) > now():
        return {"action": "busy"}
    data["current"] = None
    data["checked"] = now().isoformat()
    items = [f.status(f.load(only))] if only else f.listing()
    for p in sorted(items, key=lambda item: item["updated"]):
        if p.get("error"):
            continue
        run = p["run"]
        if not run and p["stage"] == "queued":
            raw = crew.control(f.load(p["id"]), "init")
            run = raw["run"]
        if not run:
            continue
        pr = p.get("pull_request") or {}
        pending = (p["stage"] == run["state"] == "review" and p["template"] == "repository"
                   and pr.get("state") == "pending" and pr.get("run") == run["id"]
                   and pr.get("revision") == p["revision"])
        if run["state"] != "active" and not pending:
            continue
        if any(task["state"] == "claimed" for task in run["tasks"]):
            continue
        data["current"] = dict(project=p["id"], run=run["id"], start=data["checked"],
                               expires=(now()+timedelta(minutes=55)).isoformat())
        write(data)
        return {"action": "pull_request" if pending else "coordinate", **data["current"]}
    write(data)
    return {"action": "idle"}


def close(key, run_id, start):
    data = read()
    current = data["current"]
    if not current or (current["project"], current["run"], current["start"]) != (key, run_id, start):
        raise f.Problem("Stale or mismatched cloud check.")
    p = f.status(f.load(key))
    if p["run"] and p["run"]["id"] == run_id:
        entry = receipt(p, "checked")
    else:
        entry = dict(project=key, run=run_id, time=now().isoformat(), outcome="superseded")
    data["current"] = None
    data["recent"] = [dict(start=start, **entry)] + data["recent"][:49]
    write(data)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    sub.add_parser("begin").add_argument("--project")
    done = sub.add_parser("close")
    for key in ("project", "run", "start"):
        done.add_argument(key)
    args = parser.parse_args()
    if args.command == "begin":
        # Reconcile even on idle checks. Network calls must never hold the queue lock.
        import pr_status
        pr_status.sweep(args.project)
    with f.locked():
        if args.command == "begin":
            result = begin(args.project)
        elif args.command == "close":
            result = close(args.project, args.run, args.start)
        else:
            result = read()
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (f.Problem, OSError) as error:
        sys.exit(str(error))
