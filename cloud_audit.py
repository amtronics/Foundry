"""Recheck a closed, reviewed repository run without claiming work or changing its state."""
import argparse
import json
import re
import sys

import cloud_queue
import factory as f
import repository


def reviewed(key, expected):
    project = f.status(f.load(key))
    run = project.get("run") or {}
    check = project.get("check") or {}
    pr = project.get("pull_request") or {}
    merged = (project["stage"] == "completed" and pr.get("state") == "merged" and
              pr.get("run") == expected and pr.get("revision") == project["revision"])
    if (project["template"] != "repository" or run.get("id") != expected or
            (project["stage"] != "review" and not merged) or run["state"] != project["stage"] or
            not check.get("passed") or check["revision"] != project["revision"] or
            not run["tasks"] or any(t["state"] != "done" or not t["note"] for t in run["tasks"])):
        raise f.Problem("Expected the complete, unchanged reviewed repository run.")
    stages = ("review", "completed") if merged else ("review",)
    receipt = next((v for v in cloud_queue.read()["recent"] if v["project"] == key
                    and v["run"] == expected and v["stage"] in stages), None)
    if not receipt:
        raise f.Problem("Closed cloud receipt missing.")
    fields = cloud_queue.receipt(project, "checked")
    if merged and receipt["stage"] == "review":
        # A subsequent merge does not invalidate the earlier review receipt.
        fields.update(stage="review", state="review")
    if any(receipt.get(k) != v for k,v in fields.items() if k != "time"):
        raise f.Problem("Receipt and saved workers, source or checks disagree.")
    return project, receipt


def audit(key, run, label):
    if not re.fullmatch(r"[0-9a-f]{12}", run) or not f.SLUG.fullmatch(label) or len(label)>48:
        raise f.Problem("Use the expected run ID and a short audit label.")
    began = cloud_queue.now().isoformat()
    with f.locked():
        project, receipt = reviewed(key, run)
        path = f.folder(key) / f"audit-{run}-{label}.json"
        if path.exists() or path.is_symlink():
            raise f.Problem("This audit label has already been used.")
    check = repository.check(project)
    if check["revision"] != receipt["revision"] or check["count"] != receipt["tests"] or (
            check["steps"] != project["check"]["steps"] or check["skipped"] != receipt["skipped"]):
        raise f.Problem("Independent checks did not reproduce the saved result.")
    with f.locked():
        current, latest = reviewed(key, run)
        if latest != receipt or current["version"] != project["version"] or path.exists() or path.is_symlink():
            raise f.Problem("Review or receipt changed during the audit.")
        evidence = dict(started=began, completed=cloud_queue.now().isoformat(), label=label,
                        closed_run=receipt, reproduced=check)
        f.atomic(path, (json.dumps(evidence, indent=2) + "\n").encode())
        if json.loads(path.read_bytes()) != evidence:
            raise f.Problem("Audit readback failed.")
        return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key")
    parser.add_argument("run")
    parser.add_argument("label")
    try:
        print(audit(**vars(parser.parse_args())))
    except (OSError, ValueError, f.Problem) as error:
        sys.exit(str(error))
