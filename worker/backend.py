"""Trusted VoiceOS Git and draft-delivery operations. Never mount these paths in an agent."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlencode


ROOT = Path("/var/lib/foundry-worker")
SLUG = "amtronics/VoiceOS"
ORIGIN = "https://github.com/" + SLUG + ".git"
EXCLUDED = {".env.example", ".gitignore", ".gitattributes", ".dockerignore"}
LIMIT = 64 * 1024 * 1024


def _check(ok, message="Unsafe or inconsistent VoiceOS checkout."):
    if not ok:
        raise ValueError(message)


def _sha(value):
    _check(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value))
    return value


def _run(args, data=b"", index=None):
    # Only the host's standard gh credential store may authenticate. No inherited
    # Git overrides, alternate remotes, terminal prompts, API tokens or hooks.
    env = {k: os.environ[k] for k in ("HOME", "PATH", "GH_CONFIG_DIR", "SystemRoot", "TEMP", "TMP")
           if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="https", GH_PROMPT_DISABLED="1", GH_HOST="github.com",
               GH_NO_UPDATE_NOTIFIER="1", LC_ALL="C")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    proc = subprocess.run(args, cwd=ROOT, env=env, input=data, capture_output=True, timeout=150)
    _check(proc.returncode == 0, "VoiceOS repository or GitHub operation failed.")
    return proc.stdout


def _git(cwd, *args, data=b"", index=None):
    return _run(["git", "--no-replace-objects", "-C", str(cwd),
                 "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
                 "-c", "core.autocrlf=false", "-c", "credential.helper=",
                 "-c", "credential.helper=!gh auth git-credential",
                 "-c", "user.name=Foundry", "-c", "user.email=foundry@users.noreply.github.com",
                 *args], data, index)


def _one(cwd, *args, **kwargs):
    return _git(cwd, *args, **kwargs).decode().rstrip("\r\n")


def _api(suffix="", body=None):
    args = ["gh", "api", "--hostname", "github.com", "repos/" + SLUG + suffix]
    if body is not None:
        args.extend(["--method", "POST", "--input", "-"])
    return json.loads(_run(args, json.dumps(body).encode() if body is not None else b""))


def _private():
    repo = _api()
    _check(repo["full_name"] == SLUG and repo["private"] is True
           and repo["default_branch"] == "main" and not repo["archived"],
           "Expected an active private VoiceOS repository.")


def ready():
    try:
        _private()
        return ROOT.is_dir() and ROOT.resolve() == ROOT
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return False


def head():
    _private()
    ref = _api("/git/ref/heads/main")
    _check(ref["ref"] == "refs/heads/main" and ref["object"]["type"] == "commit")
    return _sha(ref["object"]["sha"])


def _paths(taskid, revision):
    _check(isinstance(taskid, str) and re.fullmatch("voiceos-[0-9a-f]{12}", taskid))
    _sha(revision)
    _check(ROOT.is_dir() and ROOT.resolve() == ROOT)
    tree = ROOT / "voiceos-worktrees" / ("foundry-" + taskid)
    state = ROOT / "voiceos-state" / (taskid + ".json")
    cache = ROOT / "voiceos.git"
    for path in (cache, tree, state):
        _check(path.resolve() == path and not path.is_symlink())
    return cache, tree, state


def _save(state, revision, sha):
    with tempfile.NamedTemporaryFile(dir=state.parent, delete=False) as file:
        file.write(json.dumps(dict(base=revision, head=sha)).encode())
        file.flush()
        os.fsync(file.fileno())
    os.replace(file.name, state)


def _origin(path):
    for options in ([], ["--push"]):
        _check(_one(path, "remote", "get-url", *options, "--all", "origin") == ORIGIN)


def _path(name):
    _check(isinstance(name, str) and 0 < len(name.encode()) < 1024 and "\\" not in name
           and ":" not in name and all(ord(c) >= 32 and ord(c) != 127 for c in name))
    parts = name.casefold().split("/")
    _check(all(p not in ("", ".", "..", ".git", "node_modules") for p in parts))
    return parts


def _editable(name):
    parts = _path(name)
    return (not any(p.startswith(".") or p in {"deploy", "toolchain"} for p in parts)
            and parts[-1] not in {"agents.md", "pnpm-lock.yaml", "pnpm-workspace.yaml",
                                  "package.json", "package-lock.json", "yarn.lock", "dockerfile",
                                  "id_rsa", "id_ed25519", "credentials.json", "secrets.json", "fixture-cli"}
            and not parts[-1].endswith((".pem", ".pfx", ".key", ".env", ".sqlitedb",
                                        ".dump", ".p12", ".sqlite", ".sqlite3")))


def _entries(path, revision):
    result, total = {}, 0
    for item in _git(path, "ls-tree", "-rlz", "--full-tree", _sha(revision)).split(b"\0"):
        if not item:
            continue
        meta, name = item.decode().split("\t", 1)
        mode, kind, oid, size = meta.split()
        _path(name)
        total += int(size)
        _check(mode in ("100644", "100755") and kind == "blob" and name not in result
               and len(result) < 5000 and total <= LIMIT)
        result[name] = (mode, _sha(oid))
    _check(result)
    return result


def _validate(cache, tree, state, revision):
    _check(cache.is_dir() and tree.is_dir() and (tree / ".git").is_file()
           and not (tree / ".git").is_symlink() and state.is_file() and state.stat().st_nlink == 1)
    meta = json.loads(state.read_bytes())
    sha = _sha(meta["head"])
    _check(meta["base"] == revision and Path(_one(tree, "rev-parse", "--show-toplevel")).resolve() == tree
           and Path(_one(tree, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve() == cache
           and _one(tree, "branch", "--show-current") == "codex/" + tree.name
           and _one(tree, "rev-parse", "HEAD") == sha)
    _origin(tree)
    _check(not _git(tree, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=matching"))
    if sha != revision:
        _check(_one(tree, "rev-list", "--parents", "-n", "1", sha).split() == [sha, revision])
        old, new = _entries(tree, revision), _entries(tree, sha)
        _check(old != new)
        for name in old.keys() | new.keys():
            if old.get(name) != new.get(name):
                _check(_editable(name) and (name not in new or
                       new[name][0] == old.get(name, ("100644",))[0]))
    return sha


def checkout(taskid, revision):
    cache, tree, state = _paths(taskid, revision)
    if not state.exists():
        _check(not tree.exists() and head() == revision)
        for folder in (tree.parent, state.parent):
            folder.mkdir(mode=0o700, exist_ok=True)
        if not cache.exists():
            cache.mkdir(mode=0o700)
            _git(cache, "init", "--bare", "--initial-branch=main")
            _git(cache, "remote", "add", "origin", ORIGIN)
        _origin(cache)
        _git(cache, "fetch", "--no-tags", "--no-recurse-submodules", "origin",
             "refs/heads/main:refs/remotes/origin/main")
        _check(_one(cache, "rev-parse", "refs/remotes/origin/main") == revision)
        _entries(cache, revision)  # Reject special file modes before touching the worktree.
        _git(cache, "worktree", "add", "--no-track", "-b", "codex/" + tree.name, str(tree), revision)
        _save(state, revision, revision)
    _validate(cache, tree, state, revision)
    return tree


def _remote(tree):
    ref = "refs/heads/codex/" + tree.name
    values = _one(tree, "ls-remote", "--refs", "origin", ref).split()
    if not values:
        return None
    _check(len(values) == 2 and values[1] == ref)
    return _sha(values[0])


def _pulls(tree):
    args = urlencode(dict(state="all", head="amtronics:codex/" + tree.name, per_page=2))
    items = _api("/pulls?" + args)
    _check(isinstance(items, list) and len(items) <= 1)
    return items


def commit(taskid, revision, snapshot):
    cache, tree, state = _paths(taskid, revision)
    current = _validate(cache, tree, state, revision)
    base = _entries(tree, revision)
    _check(isinstance(snapshot, dict) and 0 < len(snapshot) <= 5000)
    total = 0
    proposed = {k: v for k, v in base.items() if k in EXCLUDED}
    pending = {}
    for name, body in snapshot.items():
        _path(name)
        _check(name not in EXCLUDED and type(body) is bytes)
        total += len(body)
        _check(total <= LIMIT)
        oid = hashlib.sha1(b"blob " + str(len(body)).encode() + b"\0" + body).hexdigest()
        proposed[name] = (base.get(name, ("100644",))[0], oid)
        if proposed[name] != base.get(name):
            _check(_editable(name))
            pending[name] = body
    _check(len(proposed) <= 5000 and all(_editable(n) for n in base.keys() - proposed.keys()))
    _check(not any(parent.as_posix() in proposed for name in proposed for parent in Path(name).parents))
    if proposed == _entries(tree, current):
        return current
    if current != revision:
        _private()
        _check(_remote(tree) is None and not _pulls(tree), "Never amend a published branch.")
    # Build a new index from validated bytes, with no agent paths copied onto the
    # host and no shell, symlinks, working-tree filters or wildcard pathspecs.
    for name, body in pending.items():
        _check(_one(tree, "hash-object", "-w", "--stdin", data=body) == proposed[name][1])
    with tempfile.TemporaryDirectory(dir=state.parent) as tmp:
        index = Path(tmp) / "index"
        rows = b"".join(f"{mode} {oid}\t{name}\0".encode()
                        for name, (mode, oid) in sorted(proposed.items()))
        _git(tree, "update-index", "-z", "--index-info", data=rows, index=index)
        newtree = _sha(_one(tree, "write-tree", index=index))
    sha = revision if proposed == base else _sha(_one(
        tree, "commit-tree", newtree, "-p", revision, "-m", "Foundry task " + taskid))
    _check(_entries(tree, sha) == proposed)
    _check(_validate(cache, tree, state, revision) == current)
    _git(tree, "read-tree", "-u", "-m", current, sha)
    _git(tree, "update-ref", "refs/heads/codex/" + tree.name, sha, current)
    _save(state, revision, sha)
    _check(_validate(cache, tree, state, revision) == sha)
    return sha


def diff(taskid, revision, sha):
    cache, tree, state = _paths(taskid, revision)
    _check(_validate(cache, tree, state, revision) == _sha(sha))
    raw = _git(tree, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
               "--binary", revision, sha, "--")
    _check(len(raw) <= 100000 and b"GIT binary patch" not in raw)
    return raw.decode()


def _draft(pr, tree, revision, sha):
    _check(pr["state"] == "open" and pr["draft"] is True
           and pr["head"]["repo"]["full_name"] == pr["base"]["repo"]["full_name"] == SLUG
           and pr["head"]["ref"] == "codex/" + tree.name and pr["head"]["sha"] == sha
           and pr["base"]["ref"] == "main" and pr["base"]["sha"] == revision
           and type(pr["number"]) is int and 0 < pr["number"] < 10**12)
    url = f"https://github.com/{SLUG}/pull/{pr['number']}"
    _check(pr["html_url"] == url)
    return url


def publish(taskid, revision, sha, title, summary):
    cache, tree, state = _paths(taskid, revision)
    _check(sha != revision and diff(taskid, revision, sha).strip())
    report = ROOT / "reports" / (taskid + ".json")
    _check(report.resolve() == report and report.is_file() and report.stat().st_nlink == 1)
    evidence = json.loads(report.read_bytes())
    _check(evidence["revision"] == sha and evidence["passed"] is True)
    _check(head() == revision)
    branch = "codex/" + tree.name
    remote, existing = _remote(tree), _pulls(tree)
    _check(remote in (None, sha))
    if existing:
        _check(remote == sha)
        return _draft(existing[0], tree, revision, sha)
    if remote is None:
        ref = "refs/heads/" + branch
        # Empty expected tip is a create-only compare-and-swap, never an overwrite.
        _git(tree, "-c", "push.followTags=false", "push", "--recurse-submodules=no",
             "--force-with-lease=" + ref + ":", "origin", sha + ":" + ref)
    _check(_remote(tree) == sha and head() == revision
           and _validate(cache, tree, state, revision) == sha)
    # Keep user-entered titles and agent-produced evidence out of GitHub automation
    # directives, mentions and public notifications. The full summary stays in Foundry.
    existing = _pulls(tree)
    if not existing:
        pr = _api("/pulls", {"head": branch, "base": "main", "draft": True,
                              "title": "Foundry review " + taskid,
                              "body": f"Private Foundry task {taskid}.\n\nOffline checks passed on {sha}. "
                                      "See Foundry for the change request and review evidence. "
                                      "Manual review and any required CI checks remain pending."})
        _draft(pr, tree, revision, sha)
        existing = _pulls(tree)
    _check(len(existing) == 1 and _remote(tree) == sha)
    return _draft(existing[0], tree, revision, sha)
