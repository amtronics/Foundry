"""Foundry. A local project queue, test gate and release manager for Codex."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata
import zipfile

if __name__ == "__main__":
    sys.modules["factory"] = sys.modules[__name__]

ROOT = Path(__file__).resolve().parent
PROJECTS = ROOT / "projects"
TEMPLATES = ROOT / "templates"
TYPES = {"python": "Python CLI", "web": "Web app"}
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
EXCLUDE = {"__pycache__", "node_modules", "venv", "coverage"}
SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".html", ".css", ".md", ".txt", ".json",
            ".csv", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico", ".woff2"}


class Problem(ValueError):
    """A user-correctable workflow error."""


def clean(text, label, limit=6000):
    if not isinstance(text, str) or not text.strip() or len(text) > limit or "\0" in text:
        raise Problem(f"Enter a {label} between 1 and {limit} characters.")
    return text.strip()


def folder(key):
    if not isinstance(key, str) or not SLUG.fullmatch(key) or len(key) > 64:
        raise Problem("Use a short ID with lowercase letters, digits and single hyphens.")
    path = PROJECTS / key
    if path.is_symlink():
        raise Problem("Project links are not supported.")
    return path


@contextmanager
def locked():
    """Serialize CLI and dashboard state changes without locking out app edits."""
    PROJECTS.mkdir(exist_ok=True)
    fd = os.open(PROJECTS, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        file.write(data)
    os.replace(file.name, path)


def record(p, stage, event):
    time = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    p.update(stage=stage, updated=time)
    p["events"].append({"time": time, "text": event})
    atomic(folder(p["id"]) / "project.json", (json.dumps(p, indent=2, ensure_ascii=False) + "\n").encode())
    return p


def load(key):
    file = folder(key) / "project.json"
    if file.is_symlink() or not file.is_file():
        raise Problem("Project not found.")
    p = json.loads(file.read_text())
    if p["id"] != key or p["template"] not in (*TYPES, "repository"):
        raise Problem("Invalid project metadata.")
    return p


def starter(template, name):
    base = TEMPLATES / template
    for file in sorted(base.rglob("*")):
        if file.is_file() and file.suffix in SUFFIXES:
            label = html.escape(name) if file.suffix == ".html" else name
            yield file.relative_to(base).as_posix(), file.read_bytes().replace(b"__PROJECT_NAME__", label.encode())


def create(name, template, brief, key=None, adopt=False):
    name = clean(name, "project name", 72)
    brief = clean(brief, "brief")
    if template not in TYPES:
        raise Problem("Choose a web app or Python CLI.")
    if key is None:
        ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
        key = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower())[:64].strip("-")
        if not key:
            key = "app-" + hashlib.sha256(name.encode()).hexdigest()[:8]
    path = folder(key)
    app = path / "app"
    if adopt:
        if not app.is_dir() or app.is_symlink() or (path / "project.json").exists():
            raise Problem("Adopt requires an unregistered project with an existing app/ directory.")
    else:
        if path.exists():
            raise Problem(f"Project {key} already exists. Choose another name.")
        app.mkdir(parents=True)
        for rel, data in starter(template, name):
            (app / rel).parent.mkdir(parents=True, exist_ok=True)
            (app / rel).write_bytes(data)
    return record(dict(id=key, name=name, template=template, brief=brief, plan="", check=None,
                       review="", feedback=[], events=[], releases=[]), "queued",
                  "Existing app registered" if adopt else "Brief saved and starter created")


def snapshot(key):
    """Use identical bytes for the fingerprint, file browser and release ZIP."""
    path = folder(key)
    if (path / "project.json").exists():
        project = load(key)
        if project["template"] == "repository":
            import repository
            return repository.snapshot(project)
    return read_files(path / "app")


def read_files(base):
    if base.is_symlink() or not base.is_dir():
        raise Problem("Missing app directory or unsupported link.")
    files = {}
    size = 0
    for root, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if d not in EXCLUDE and not d.startswith(".")]
        if any((Path(root) / d).is_symlink() for d in dirs):
            raise Problem("Remove linked directories from app/.")
        for name in names:
            path = Path(root) / name
            if name.startswith(".") or path.suffix == ".pyc":
                continue
            rel = path.relative_to(base).as_posix()
            if (path.is_symlink() or not path.is_file() or "\\" in rel or ":" in rel
                    or path.suffix.lower() not in SUFFIXES or name.lower() in {"credentials.json", "secrets.json"}):
                raise Problem(f"Remove unsupported or sensitive file from app/{rel}.")
            size += path.stat().st_size
            if size > 16_000_000 or len(files) >= 500:
                raise Problem("App exceeds 16 MB or 500 files.")
            files[rel] = path.read_bytes()
    return files


def digest(files):
    records = [(name, hashlib.sha256(data).hexdigest()) for name, data in sorted(files.items())]
    return hashlib.sha256(json.dumps(records).encode()).hexdigest()


def status(p):
    view = p.copy()
    if p.get("run"):
        from crew import public
        view["run"] = public(p["run"])
    else:
        view["run"] = None
    view.setdefault("history", [])
    try:
        if p["template"] == "repository":
            import repository
            files, modified = repository.snapshot(p, details=True)
            view["repository"] = dict(p["repository"], changes=modified)
            if p.get("pull_request"):
                import pr_status
                view["pr_status"] = pr_status.observation(p)
        else:
            files = snapshot(p["id"])
        revision = digest(files)
        view.update(files=sorted(files), revision=revision)
        if p["stage"] in ("verified", "review", "released", "completed") and p["check"]["revision"] != revision:
            view["stage"] = "changed"
    except (Problem, OSError, ValueError) as error:
        view.update(files=[], stage="changed", revision=None, error=str(error))
    # An approval must apply to the revision and review the user actually saw.
    view["version"] = digest({"state": json.dumps(p, sort_keys=True).encode(),
                              "revision": (view["revision"] or "").encode()})
    return view


def listing():
    projects = [status(load(path.name)) for path in PROJECTS.iterdir()
                if SLUG.fullmatch(path.name) and not path.is_symlink() and (path / "project.json").is_file()]
    return sorted(projects, key=lambda p: p["updated"], reverse=True)


def manual(key):
    p = load(key)
    if p.get("run") or p["template"] == "repository":
        raise Problem("Use crew.py dispatch for orchestrated projects. Request changes to start a new run.")
    return p


def start(key, plan):
    p = manual(key)
    p.update(plan=clean(plan, "plan"), check=None, review="")
    return record(p, "building", "Implementation plan saved")


def validate(p, files):
    web = p["template"] == "web"
    template = dict(starter(p["template"], p["name"]))
    if not files.get("README.md", b"").strip() or files["README.md"] == template["README.md"]:
        raise Problem("Write a project README with usage and test instructions.")
    if web and not files.get("index.html", b"").strip():
        raise Problem("Add index.html for the web app.")
    source = (".js", ".cjs", ".mjs", ".html") if web else (".py",)

    def is_test(name):
        return name.endswith((".test.js", ".test.cjs", ".test.mjs")) if web else Path(name).match("test*.py")

    changed = [name for name, data in files.items() if data.strip() and data != template.get(name)]
    if not any(name.endswith(source) and not is_test(name) for name in changed):
        raise Problem("Implement the brief before verification.")
    if not any(is_test(name) for name in changed):
        raise Problem("Add tests for the brief before verification.")


def run_tests(p, files):
    web = p["template"] == "web"
    if web:
        # Node's --test can count a whole file without any registered tests as a pass.
        script = ("import {pathToFileURL} from 'node:url'; "
                  "for (const file of process.argv.slice(1)) await import(pathToFileURL(file));")
        tests = sorted(n for n in files if n.endswith((".test.js", ".test.mjs", ".test.cjs")))
        cmd = ["node", "--test-reporter=tap", "--input-type=module", "-e", script, "--", *tests]
    else:
        cmd = [sys.executable, "-B", "-m", "unittest", "discover", "-v"]
    env = {"PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1", "NO_COLOR": "1"}
    # Test exactly what the ZIP would contain, without the development tree.
    with tempfile.TemporaryDirectory(dir=PROJECTS) as tmp, tempfile.TemporaryFile(dir=PROJECTS) as log:
        for name, data in files.items():
            file = Path(tmp) / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        try:
            result = subprocess.run(cmd, cwd=tmp, env=env, timeout=60,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        except subprocess.TimeoutExpired:
            raise Problem("Tests exceeded 60 seconds.") from None
        except OSError as error:
            raise Problem(f"Could not start {cmd[0]}: {error}") from error
        log.seek(max(0, log.tell() - 12000))
        output = log.read().decode(errors="replace")
    pattern = r"^# pass (\d+)" if web else r"^Ran (\d+) tests?"
    match = re.search(pattern, output, re.M)
    count = int(match[1]) if match else 0
    skipped = re.search(r"^# (?:skipped|todo|cancelled) [1-9]|^OK \(.+\)", output, re.M)
    if result.returncode or not count or skipped:
        raise Problem("Tests failed, skipped or no tests ran.\n" + output)
    return count, output


def check_files(p):
    if p["template"] == "repository":
        import repository
        return repository.check(p)
    key = p["id"]
    files = snapshot(key)
    revision = digest(files)
    validate(p, files)
    count, output = run_tests(p, files)
    if revision != digest(snapshot(key)):
        raise Problem("Files changed during testing. Verify again.")
    return {"passed": True, "count": count, "log": output, "revision": revision}


def verify(key):
    p = manual(key)
    if not p["plan"]:
        raise Problem("Save an implementation plan with start first.")
    p.update(check=None, review="")
    try:
        p["check"] = check_files(p)
    except (Problem, OSError) as error:
        p["check"] = {"passed": False, "count": 0, "log": str(error)}
        record(p, "failed", "Verification failed")
        raise
    count = p["check"]["count"]
    return record(p, "verified", f"{count} tests passed")


def submit(key, note):
    p = manual(key)
    if status(p)["stage"] != "verified":
        raise Problem("Verify this version before submitting for approval.")
    p["review"] = clean(note, "review note")
    return record(p, "review", "Ready for human review")


def require_checks(p):
    if p.get("repository", {}).get("profile") == "unconfigured":
        raise Problem("This repository needs a supported offline check setup before it can run tasks.")


def revise(key, note):
    p = load(key)
    require_checks(p)
    pr = p.get("pull_request") or {}
    if p.get("repository", {}).get("by_commit") and not (
            p.get("run") and (pr.get("state") == "open" and pr.get("draft") or
                              pr.get("state") == "blocked" or p["run"]["state"] == "blocked")):
        raise Problem("Use New task to start from GitHub main. Request changes only on an existing draft.")
    if p["template"] == "repository" and (
            p["stage"] == "completed" or pr.get("state") in ("closed", "merged", "diverged")
            or pr.get("state") == "open" and pr.get("draft") is not True):
        raise Problem("This PR cannot receive automatic edits. Start a new change on the latest base.")
    note = clean(note, "change request")
    if p["stage"] != "queued" or "queued_feedback_start" not in p:
        p["queued_feedback_start"] = len(p["feedback"])
    p["feedback"].append(note)
    if p.get("run"):
        from crew import archive
        archive(p)
    p.update(plan="", review="", check=None)
    return record(p, "queued", "Changes requested")


def approve(key, version):
    p = load(key)
    if p["template"] == "repository":
        raise Problem("Repository work requires diff review. Use repo_handoff.py only after human approval.")
    current = status(p)
    if current["stage"] != "review" or current["version"] != version:
        raise Problem("This version is not ready for approval. Refresh and check its test results.")
    files = snapshot(key)
    if digest(files) != p["check"]["revision"]:
        raise Problem("Source changed. Verify it again.")
    number = len(p["releases"]) + 1
    name = f"{key}-v{number}.zip"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, data in sorted(files.items()):
            archive.writestr(path, data)
    data = buffer.getvalue()
    atomic(folder(key) / name, data)
    p["releases"].append({"name": name, "sha256": hashlib.sha256(data).hexdigest(),
                          "revision": current["revision"]})
    if p.get("run"):
        from crew import event
        p["run"]["state"] = "released"
        event(p["run"], f"Human approved package v{number}")
    return record(p, "released", f"Approved and packaged v{number}")


def prompt(key):
    p = load(key)
    if p["template"] == "repository":
        if p["stage"] == "completed":
            return f"Inspect completed repository project {key} and its merge record. Leave its files unchanged."
        return (f"In {ROOT}, follow AGENTS.md and .agents/skills/software-factory/SKILL.md "
                f"to coordinate repository project {key} using crew.py and its pinned worktrees. "
                "Use a separate native subagent per change. Inspect the diff and isolated checks. Verify the automatic draft PR and return its Files changed link. Leave merging and deployment to the user.")
    return (f"In {ROOT}, follow AGENTS.md and .agents/skills/software-factory/SKILL.md "
            f"to start or continue the multi-agent run for {p['id']} with crew.py. "
            "Dispatch each change to a separate native Codex worker, verify and review, then stop for my approval before packaging.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    new = commands.add_parser("new")
    new.add_argument("name")
    new.add_argument("--template", choices=TYPES, required=True)
    new.add_argument("--brief", required=True)
    new.add_argument("--id", dest="key")
    new.add_argument("--adopt", action="store_true")
    for action, arg in (("show", None), ("prompt", None), ("start", "plan"), ("verify", None),
                        ("submit", "note"), ("revise", "note"), ("approve", "version")):
        parser = commands.add_parser(action)
        parser.add_argument("key")
        if arg:
            parser.add_argument("--" + arg, required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=3000, type=int)
    args = vars(cli.parse_args())
    action = args.pop("action")
    if action == "serve":
        from server import serve_dashboard
        serve_dashboard(**args)
        return
    with locked():
        if action == "list":
            for p in listing():
                print(f"{p['id']:24} {p['stage']:10} {p['name']}")
        elif action == "show":
            print(json.dumps(status(load(args["key"])), ensure_ascii=False, indent=2))
        elif action == "prompt":
            print(prompt(args["key"]))
        else:
            fn = {"new": create, "start": start, "verify": verify, "submit": submit,
                  "revise": revise, "approve": approve}[action]
            p = fn(**args)
            print(p["id"], p["stage"], "—", p["events"][-1]["text"])
            if action == "verify":
                print(p["check"]["log"])
            if action == "approve":
                print(folder(p["id"]) / p["releases"][-1]["name"])


if __name__ == "__main__":
    try:
        main()
    except (Problem, OSError, ValueError) as error:
        sys.exit(str(error))
