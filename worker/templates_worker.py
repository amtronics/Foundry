"""Serial Foundry coordinator for templates and registered project tasks.

The caller supplies a sandboxed test adapter and a fresh isolated Codex turn per
assignment. No credential access, child coordination, publishing or approvals.
"""
from datetime import datetime
import json
from pathlib import Path
import threading
import tempfile

import cloud_queue as queue
import crew
import factory as f
import project_tasks
import repository
import repo_checks
from wire import restore, scan


def _eligible(project):
    return (project["template"] in ("python", "web") or
            project["template"] == "repository" and bool(project.get("repository", {}).get("commit")))


def _candidate():
    """Only queued briefs or active runs are eligible. Never resume a paused run."""
    current = queue.read()["current"]
    if current and datetime.fromisoformat(current["expires"]) > queue.now():
        return None
    choices = []
    for path in f.PROJECTS.iterdir():
        if (not f.SLUG.fullmatch(path.name) or path.is_symlink()
                or not (path / "project.json").is_file()):
            continue
        project = f.load(path.name)
        run = crew.public(project.get("run"))
        if run and run["state"] == "blocked" and project["run"]["state"] == "active":
            crew.expire(project["run"])
            crew.save(project, "Expired claim reached a run limit")
        request = project_tasks.next_request(project)
        if request:
            choices.append((request["created"], path.name))
            continue
        if not _eligible(project):
            continue
        if run:
            if run["state"] != "active" or any(t["state"] == "claimed" for t in run["tasks"]):
                continue
        elif project["stage"] != "queued":
            continue
        if not f.status(project).get("error"):
            choices.append((project["updated"], path.name))
    return min(choices)[1] if choices else None


def has_work():
    with f.locked():
        return _candidate() is not None


def _owns(reservation):
    return (queue.read()["current"] == {k: v for k, v in reservation.items() if k != "action"}
            and datetime.fromisoformat(reservation["expires"]) > queue.now())


def _current(reservation, job):
    if not _owns(reservation):
        raise f.Problem("Queue reservation has expired or changed.")
    project = f.load(reservation["project"])
    if (not _eligible(project) or
            (project.get("run") or {}).get("id") != reservation["run"]):
        raise f.Problem("Assignment superseded.")
    crew.matching(project, job["id"], job["lease"])
    return project


def _renew(stop, reservation, job, interval):
    while not stop.wait(interval):
        try:
            with f.locked():
                project = _current(reservation, job)
                crew.handoff(project, "heartbeat", job["id"], job["lease"])
        except (OSError, ValueError):
            return  # Every subsequent state transition checks both leases again.


def _interrupted(reservation, job):
    """Undo only our own incomplete reservation before waiting out a quota window.

    A suspended role can now wait for days without expiring, holding the queue,
    or losing a retry. The new lease gets a fresh staging copy. No partial output
    is integrated. Revocation, expiry and operator pause remain authoritative.
    """
    with f.locked():
        try:
            project = _current(reservation, job)
        except f.Problem:
            return
        run = project["run"]
        task = crew.task_for(run, job["id"])
        event = "Interrupted before handoff. Reservation returned pending subscription or service recovery."
        crew.event(run, event, task)
        crew.clear_claim(task, "waiting")
        task["attempts"] -= 1
        run["used"] -= 1
        crew.schedule(run)
        crew.save(project, event)


def _prompt(job):
    instructions = (
        "\n\nYour assignment ID is " + job["agent"] + ". Work only in /task. "
        "The coordinator handles checks separately. Never run application or test code. "
        "Respond only with a JSON object containing decision and note. "
        'Use {"decision":"pass","note":"Concrete evidence and limitations"} only for completed work. '
        'Use {"decision":"fail","note":"Reason"} if incomplete or blocked. '
        "Use fewer than 5000 characters. Do not include secrets or full logs."
    )
    if job["id"] in ("review", "security"):
        instructions += ' For any finding requiring repairs use {"decision":"reject","note":"Actionable findings"}.'
    if job["id"] == "plan":
        instructions += (
            ' Put the plan inside note. For one feature, use a short string including its QA criteria. '
            'For a checklist or independent implementation changes, use this response shape: '
            '{"decision":"pass","note":{"contract":"Shared design and QA criteria",'
            '"changes":[{"summary":"First change"},{"summary":"Second change"}]}}. '
            'Copy requested_changes exactly in order if present. Only include paths when known. '
            'QA has a separate assignment. Never assign tests to an implementation change. '
            'Return exactly one JSON object without Markdown.'
        )
    return job["prompt"].replace(job["workdir"], "/task") + instructions


class InvalidHandoff(ValueError):
    """Only fixed, safe-to-display validation messages belong here."""


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise InvalidHandoff("Duplicate JSON fields. Provide each field exactly once.")
    return fields


def _decode(text):
    try:
        return json.loads(text, object_pairs_hook=_unique_fields)
    except (json.JSONDecodeError, RecursionError):
        raise InvalidHandoff("Return one valid JSON object without surrounding text.") from None


def _parse(job, answer):
    planner = job["id"] == "plan"
    if not isinstance(answer, str):
        raise InvalidHandoff("Expected a JSON response.")
    answer = answer.strip()
    if planner:
        # Allow one fenced JSON document only, never extract fragments from prose.
        lines = answer.splitlines()
        if len(lines) >= 3 and lines[0].lower() in ("```json", "```") and lines[-1] == "```":
            answer = "\n".join(lines[1:-1])
    value = _decode(answer)
    plan_fields = {"contract", "changes"}
    if planner and isinstance(value, dict) and set(value) == plan_fields:
        # Earlier architect instructions also documented the bare plan. It still
        # passes through crew.plan_contract and all scope and budget checks.
        value = {"decision": "pass", "note": value}
    if not isinstance(value, dict) or set(value) != {"decision", "note"}:
        raise InvalidHandoff("Expected exactly decision and note. Put the plan inside note.")
    decision = value["decision"]
    action = {"pass": "finish", "fail": "fail", "reject": "reject"}.get(decision) if isinstance(decision, str) else None
    if not action or (action == "reject" and job["id"] not in ("review", "security")):
        raise InvalidHandoff("Use pass or fail. Only reviewers may reject.")
    note = value["note"]
    if action == "finish" and planner:
        if isinstance(note, str) and note.lstrip().startswith("{"):
            note = _decode(note)
        if isinstance(note, dict):
            if set(note) != plan_fields:
                raise InvalidHandoff("The plan object needs exactly contract and changes.")
            note = json.dumps(note, ensure_ascii=False, separators=(",", ":"))
    try:
        return action, f.clean(note, "handoff")
    except f.Problem as error:
        raise InvalidHandoff(str(error)) from None


def _complete(reservation, job, answer):
    with f.locked():
        try:
            project = _current(reservation, job)
        except f.Problem:
            return
        try:
            action, note = _parse(job, answer)
            crew.handoff(project, action, job["id"], job["lease"], note, job["agent"])
        except (ValueError, TypeError, RecursionError) as error:
            # Reload on failure: plan validation and handoffs can mutate the in-memory record.
            project = _current(reservation, job)
            if job["id"] == "plan":
                reason = (str(error) if isinstance(error, (InvalidHandoff, crew.PlanError))
                          else "Could not validate the plan. Check the format and implementation paths.")
                message = "Plan rejected. " + reason
            elif isinstance(error, InvalidHandoff):
                message = "Invalid handoff. " + str(error)
            else:
                message = "Could not integrate the handoff. Review file ownership and the assigned scope."
            crew.handoff(project, "fail", job["id"], job["lease"], message)


def _repository_turn(ask, reservation, job):
    """The isolated agent gets validated bytes only, never a Git pointer or host path."""
    with f.locked():
        project = _current(reservation, job)
        task = crew.task_for(project["run"], job["id"])
        directory = task.get("directory")
        before = repository.snapshot(project, directory)
    with tempfile.TemporaryDirectory(dir=f.folder(project["id"]), prefix=".assignment-") as tmp:
        root = Path(tmp)
        restore(root, before)
        reply = ask(root, _prompt(job), directory is not None)
        after = scan(root)
    changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
    if changed:
        with f.locked():
            project = _current(reservation, job)
            task = crew.task_for(project["run"], job["id"])
            if (not directory or directory != task.get("directory")
                    or not all(crew.owned(project, task, name) for name in changed)
                    or repository.snapshot(project, directory) != before):
                raise f.Problem("The assigned file scope or staged inputs changed.")
            repository.apply_files(repository.directory(project, directory), after, changed)
            if repository.snapshot(project, directory) != after:
                raise f.Problem("The staged tree does not match the returned changes.")
    return reply


def tick(ask, can_start, *, refresh_foundry=None):
    """Run up to one AI assignment, possibly crossing a local verification gate."""
    if not has_work() or not can_start():
        return False
    if getattr(f.run_tests, "__module__", None) == f.__name__:
        raise RuntimeError("Template checks require an isolated test adapter.")
    with f.locked():
        key = _candidate()
        if not key:
            return False
        first = f.load(key)
        pending = project_tasks.next_request(first)
        update = (first.get("repository", {}).get("by_commit") and pending and
                  pending["status"] == "queued")
    if update:
        if not refresh_foundry:
            raise f.Problem("Foundry tasks require a fresh GitHub main check.")
        if not refresh_foundry(pending["id"]):
            return True
    with f.locked():
        if _candidate() != key:
            return True
        project = f.load(key)
        if project["template"] == "repository" and repo_checks.check.__module__ == "repo_checks":
            raise RuntimeError("Repository checks require an isolated test adapter.")
        request = project_tasks.next_request(project)
        if project.get("repository", {}).get("by_commit") and request and request["status"] == "queued":
            if not update or request["id"] != pending["id"]:
                return True  # A cancellation or another operator changed the queue during the fetch.
        action = project_tasks.start(project, request) if request else "run"
        if not action:
            return True
        if action == "run":
            reservation = queue.begin(key)
            if reservation["action"] != "coordinate":
                return False
    if action == "verify":
        project_tasks.verify(project, request["id"])
        return True
    try:
        result = crew.dispatch(key, limit=1, expect_run=reservation["run"])
        if not result["jobs"]:
            return True
        job = result["jobs"][0]
        with f.locked():
            project = _current(reservation, job)
            minutes = project["run"]["settings"]["minutes"]
        stop = threading.Event()
        heartbeat = threading.Thread(target=_renew, daemon=True,
                                     args=(stop, reservation, job, min(180, minutes * 20)))
        heartbeat.start()
        try:
            if project["template"] == "repository":
                answer = _repository_turn(ask, reservation, job)
            else:
                answer = ask(Path(job["workdir"]), _prompt(job), job["role"] in ("developer", "qa"))
        except ValueError:
            answer = json.dumps(dict(decision="fail", note="Source changed or edits exceeded the assigned scope."))
        except (RuntimeError, OSError, TimeoutError):
            _interrupted(reservation, job)
            raise
        finally:
            stop.set()
            heartbeat.join()
        _complete(reservation, job, answer)
        return True
    finally:
        with f.locked():
            if _owns(reservation):
                queue.close(key, reservation["run"], reservation["start"])
