"""Pin GitHub projects to local Git worktrees. No repository code runs at intake."""
import argparse
from hashlib import sha1
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys

import factory as f
import check_profiles as profiles

SLUG = profiles.SLUG
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,80}")
REF = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
WRITERS = {"build", "tests", "frontend", "database"}
LIMIT = 64 * 1024 * 1024


def git(directory, *args, network=False):
    env = {"PATH": os.environ["PATH"], "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C"}
    if network:
        for key in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy",
                    "no_proxy", "SSL_CERT_FILE", "GIT_SSL_CAINFO"):
            if key in os.environ:
                env[key] = os.environ[key]
    try:
        proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                               "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                               "-c", "credential.helper=", *args], cwd=directory, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=120 if network else 20)
    except subprocess.TimeoutExpired as exc:
        raise f.Problem(f"Git {args[0]} timed out.") from exc
    if proc.returncode:
        raise f.Problem(f"Git {args[0]} failed. Check repository access, the pinned base and worktree.")
    return proc.stdout


def ref(directory, name):
    return git(directory, "rev-parse", "--verify", name).decode().strip()


def validate_config(r):
    if (not SLUG.fullmatch(r["slug"]) or len(r["base"]) > 180 or ".." in r["base"]
            or any(not REF.fullmatch(part) or part.endswith((".", ".lock")) for part in r["base"].split("/"))
            or r["mode"] not in ("extend", "maintain")
            or r["profile"] not in ("node", "voiceos", "static", "foundry", "unconfigured")):
        raise f.Problem("Expected GitHub owner/repo, a simple base branch and supported mode/profile.")
    if r["profile"] == "voiceos" and r["slug"].lower() != "amtronics/voiceos":
        raise f.Problem("VoiceOS profile requires amtronics/VoiceOS.")
    if r["profile"] == "static" and not r.get("check_profile"):
        raise f.Problem("Register static sites with automatic checks.")
    if r["profile"] == "foundry" and (
            r["slug"].casefold() != profiles.FOUNDRY_SLUG.casefold() or r["base"] != "main"
            or not r.get("check_profile") or not profiles.REV.fullmatch(r.get("commit", ""))):
        raise f.Problem("Foundry maintenance requires automatic checks on amtronics/Foundry main.")
    if r.get("by_commit") and r["profile"] != "foundry":
        raise f.Problem("Unexpected checkout layout.")
    if r["profile"] == "unconfigured" and not r.get("check_profile", {}).get("blockers"):
        raise f.Problem("Missing repository check configuration.")


def checkout_root(p):
    root = f.folder(p["id"])
    r = p["repository"]
    if r.get("by_commit"):
        validate_config(r)
        root = root / "checkouts" / r["commit"]
        if root.resolve() != root:
            raise f.Problem("Unexpected link in the pinned checkout path.")
    return root


def directory(p, worker=None):
    r = p["repository"]
    validate_config(r)
    name = worker if worker is not None else r["branch"].removeprefix("codex/")
    if not NAME.fullmatch(name) or (worker is None and r["branch"] != "codex/" + name):
        raise f.Problem("Unexpected worktree branch.")
    root = checkout_root(p)
    path = root / (r["slug"].split("/")[1] + "-worktrees") / name
    if path.resolve() != path or (worker is None and str(path) != r["workdir"]):
        raise f.Problem("Worktree path changed or linked.")
    return path


def primary(p):
    r = p["repository"]
    validate_config(r)
    path = checkout_root(p) / r["slug"].split("/")[1]
    if path.resolve() != path or (path / ".git").is_symlink() or not (path / ".git").is_dir():
        raise f.Problem("Expected an unlinked local primary checkout.")
    if git(path, "remote", "get-url", "origin").decode().strip() != url(r):
        raise f.Problem("Origin must match the configured GitHub repository.")
    return path


def url(r):
    return "https://github.com/" + r["slug"] + ".git"


def verify_tree(p, worker=None):
    r, path = p["repository"], directory(p, worker)
    repo = primary(p)
    anchor = path / ".git"
    if (anchor.is_symlink() or not anchor.is_file() or anchor.stat().st_size > 4096
            or not anchor.read_text().strip().startswith("gitdir: ")):
        raise f.Problem("Not a Foundry worktree.")
    gitdir = Path(anchor.read_text().strip()[8:])
    if gitdir.resolve().parent != repo / ".git/worktrees" or gitdir.is_symlink():
        raise f.Problem("Wrong worktree repository.")
    if (git(path, "rev-parse", "--show-toplevel").decode().strip() != str(path)
            or git(path, "branch", "--show-current").decode().strip() != "codex/" + path.name
            or ref(path, "HEAD") != r["commit"] or ref(path, "origin/" + r["base"]) != r["commit"]):
        raise f.Problem("Worktree, branch or pinned revision changed. Inspect before continuing.")
    return path


def safe_path(name):
    parts = name.split("/")
    if (any(t in ("", ".", "..", ".git") for t in parts) or "\\" in name
            or any(ord(c) < 32 for c in name) or len(name) > 512):
        raise f.Problem("Unsafe repository path.")
    lower = parts[-1].lower()
    if ((lower.startswith(".env") and lower != ".env.example") or
            lower in {".npmrc", ".netrc", "credentials.json", "secrets.json", "id_rsa", "id_ed25519"}
            or lower.endswith((".pem", ".key", ".p12", ".pfx", ".dump"))):
        raise f.Problem("Remove sensitive files from the repository before registering it.")


def editable(name):
    safe_path(name)
    return (not any(t.startswith(".") for t in name.split("/"))
            and not name.startswith(("deploy/", "node_modules/"))
            and name not in {"AGENTS.md", "pnpm-lock.yaml", "pnpm-workspace.yaml", "package.json",
                             "package-lock.json", "yarn.lock"})


def baseline(path):
    entries = {}
    for item in git(path, "ls-tree", "-rz", "--full-tree", "HEAD").split(b"\0"):
        if not item:
            continue
        header, name = item.split(b"\t", 1)
        mode, kind, sha = header.decode().split()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise f.Problem("Git submodules and symbolic links are unsupported.")
        name = name.decode()
        safe_path(name)
        entries[name] = (sha, mode)
    return entries


def blob(data):
    return sha1(b"blob %d\0" % len(data) + data).hexdigest()


def changes(base, files):
    result = []
    for name in sorted(set(base) | files.keys()):
        if name not in files:
            status = "deleted"
        elif name not in base:
            status = "added"
        elif base[name][0] != blob(files[name]):
            status = "modified"
        else:
            continue
        if not editable(name):
            raise f.Problem("Protected repository file changed: " + name)
        result.append(dict(path=name, status=status))
    return result


def validate_size(files):
    if len(files) > 5000 or sum(map(len, files.values())) > LIMIT:
        raise f.Problem("Repository exceeds 5,000 files or 64 MiB.")


def snapshot(p, worker=None, *, details=False):
    path = verify_tree(p, worker)
    base = baseline(path)
    names = set(base)
    names.update(n.decode() for n in git(path, "ls-files", "--cached", "--others", "--exclude-standard", "-z").split(b"\0") if n)
    if len(names) > 5000:
        raise f.Problem("Too many repository files.")
    files, total = {}, 0
    for name in sorted(names):
        safe_path(name)
        file = path / name
        if file.is_symlink() or file.resolve() != file:
            raise f.Problem("No links are permitted in a project snapshot.")
        if not file.exists():
            continue
        info = file.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise f.Problem("Expected ordinary unlinked files.")
        if bool(info.st_mode & stat.S_IXUSR) != (base.get(name, (None, "100644"))[1] == "100755"):
            raise f.Problem("File mode changed in worktree.")
        total += info.st_size
        if total > LIMIT:
            raise f.Problem("Repository exceeds 64 MiB.")
        files[name] = file.read_bytes()
    modified = changes(base, files)
    return (files, modified) if details else files


def new_tree(p, worker):
    r = p["repository"]
    location = directory(p, worker)
    checkout = primary(p)
    if location.exists() or ref(checkout, "origin/" + r["base"]) != r["commit"]:
        raise f.Problem("Worktree already exists or base changed.")
    git(checkout, "worktree", "add", "--no-track", "-b", "codex/" + worker,
        str(location), "origin/" + r["base"])
    return verify_tree(p, worker)


def apply_files(path, files, changed):
    for name in changed:
        if not editable(name):
            raise f.Problem("File is outside task ownership.")
        target = path / name
        if target.resolve() != target or target.is_dir() or any(d.is_file() for d in target.parents):
            raise f.Problem("Unsafe repository file or directory conflict.")
    for name in sorted(changed):
        target = path / name
        if name not in files:
            target.unlink()
        else:
            executable = target.exists() and target.stat().st_mode & stat.S_IXUSR
            target.parent.mkdir(parents=True, exist_ok=True)
            f.atomic(target, files[name])
            target.chmod(0o755 if executable else 0o644)


def stage(p, worker, files):
    path = new_tree(p, worker)
    base = baseline(path)
    apply_files(path, files, [c["path"] for c in changes(base, files)])
    if snapshot(p, worker) != files:
        raise f.Problem("The new worktree does not match the assigned snapshot.")


def owner(p, name):
    if not editable(name):
        return None
    if (name.startswith(("tests/", "test/", "__tests__/")) or re.search(r"(\.test|\.spec)\.[cm]?[jt]sx?$", name)
            or p["repository"].get("profile") == "foundry" and re.fullmatch(r"worker/test_[^/]+\.py", name)):
        return "tests"
    if p["repository"].get("split"):
        if name.startswith(("public/", "frontend/", "client/", "web/")):
            return "frontend"
        if name.endswith(".sql") or name.startswith(("migrations/", "db/", "prisma/")) or name.endswith("/database.ts"):
            return "database"
    return "build"


def register(name, key, repo, mode, profile, brief, base="main", existing=None, split=False,
             unit_only=False, hold=False, *, dashboard=False):
    name, brief = f.clean(name, "name", 72), f.clean(brief, "brief")
    automatic = profile == "auto"
    if dashboard and not (automatic and existing and hold):
        raise f.Problem("Dashboard imports require an inspected checkout and automatic checks.")
    if automatic:
        # A provisional supported runner is needed for the checkout invariants.
        # No project is recorded until its actual inputs have been analysed.
        profile = "voiceos" if repo.casefold() == profiles.VOICE_SLUG.casefold() else "node"
    r = dict(slug=repo, base=base, mode=mode, profile=profile, split=split,
             postgres=profile == "voiceos" and not unit_only)
    validate_config(r)
    root = f.folder(key)
    if root.exists() and not existing:
        raise f.Problem("Choose an unused project ID. Existing worktrees are never overwritten.")
    if (root / "project.json").exists() or (root / "project.json").is_symlink():
        raise f.Problem("This project is already registered.")
    p = dict(id=key, name=name, template="repository", repository=r, brief=brief, feedback=[],
             plan="", check=None, review="", releases=[], events=[])
    if not existing:
        root.mkdir(parents=True)
        git(root, "clone", "--no-tags", "--single-branch", "--branch", base, "--",
            url(r), repo.split("/")[1], network=True)
    checkout = primary(p)
    git(checkout, "worktree", "list")
    git(checkout, "status", "--short", "--branch")
    if not existing:
        git(checkout, "fetch", "origin", base, network=True)
    r["commit"] = ref(checkout, "origin/" + base)
    task = existing or "foundry-" + secrets.token_hex(5)
    r.update(branch="codex/" + task, workdir=str(directory(p, task)))
    if not existing:
        new_tree(p, task)
    files, modified = snapshot(p, details=True)
    if modified:
        raise f.Problem("Registration requires a clean dedicated worktree.")
    if automatic:
        try:
            plan = profiles.analyse(repo, r["commit"], files, unit_only=unit_only)
            if not dashboard:
                profiles.require_ready(plan)
        except ValueError as exc:
            raise f.Problem("Automatic checks need review. " + str(exc)) from None
        if (dashboard and not plan["blockers"] and plan["profile"] == "node"
                and repo.casefold() != profiles.HOKM_SLUG.casefold()
                and plan["required"] != ["node24", "node-test"]):
            plan["blockers"].append("This project needs an offline worker with its dependencies and checks installed.")
        r["profile"] = "unconfigured" if plan["blockers"] else plan["profile"]
        r["check_profile"] = profiles.public_plan(plan)
        validate_config(r)
    if dashboard:
        import project_tasks
        if r["profile"] != "unconfigured":
            import repo_checks
            repo_checks.validate(p, files)
            project_tasks.initial_verification(p)
        return f.record(p, "idle", "Connected " + repo + " at " + r["commit"][:12])
    if r["profile"] not in ("static","foundry") and "package.json" not in files:
        raise f.Problem("A Node package.json is required for this profile.")
    if hold:
        import crew
        p["run"] = crew.make_run(crew.settings({}), p)
        if p["run"]["state"] == "blocked":
            return crew.save(p, p["run"]["reason"])
        return crew.control(p, "pause")
    return f.record(p, "queued", "Registered " + repo + " at " + r["commit"][:12])


def check(p):
    from repo_checks import check as verify
    files = snapshot(p)
    result = verify(p, files)
    if (not result.get("passed") or result["revision"] != f.digest(files)
            or result["revision"] != f.digest(snapshot(p))):
        raise f.Problem("Repository changed during verification or checks failed.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add")
    add.add_argument("name")
    add.add_argument("--id", dest="key", required=True)
    add.add_argument("--repo", required=True)
    add.add_argument("--base", default="main")
    add.add_argument("--brief", required=True)
    add.add_argument("--profile", choices=("auto", "node", "voiceos"), default="auto",
                     help="Generate checks from the pinned commit, or choose a legacy runner")
    add.add_argument("--mode", choices=("extend", "maintain"), required=True)
    add.add_argument("--existing", metavar="WORKTREE_ID", help="Register an existing clean Foundry worktree")
    add.add_argument("--split", action="store_true", help="Separate frontend and database ownership")
    add.add_argument("--unit-only", action="store_true", help="Skip the VoiceOS PostgreSQL group")
    add.add_argument("--hold", action="store_true", help="Register paused until explicitly resumed")
    for item in ("diff", "check"):
        sub.add_parser(item).add_argument("key")
    args = vars(parser.parse_args())
    action = args.pop("action")
    with f.locked():
        if action == "add":
            p = register(**args)
            print(json.dumps(dict(project=p["id"], stage=p["stage"], **p["repository"]), indent=2))
            return
        p = f.load(args["key"])
        if p["template"] != "repository":
            raise f.Problem("Expected a repository project.")
    if action == "diff":
        import repo_handoff
        print(repo_handoff.diff(p, snapshot(p)), end="")
    else:
        print(json.dumps(check(p), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (f.Problem, OSError, ValueError) as error:
        sys.exit(str(error))
