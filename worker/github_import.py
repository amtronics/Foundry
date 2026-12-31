"""Read one GitHub branch tip for Foundry, without exporting host credentials or Git config."""
import base64
import json
import os
import re
import signal
import subprocess
import tempfile

import wire


# The wire reads one 96 MiB JSON line, including the base64 encoded pack.
PACK_LIMIT = 68 * 1024 * 1024
SLUG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}")
PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
SHA = re.compile(r"[0-9a-f]{40}")
ACCESS = "Repository unavailable. Check the GitHub link and the connected account’s access."
BRANCH = "No readable default branch. Add a commit on GitHub or check the branch and retry."
MOVED = "The default branch changed during import. Please try again."
SIZE = "Foundry supports up to 5,000 files and 64 MiB in a repository snapshot."
FILES = "This repository contains unsafe paths, symbolic links, or submodules."


class Rejected(Exception):
    """Only fixed, non-sensitive messages may cross the RPC boundary."""


def _require(condition, message):
    if not condition:
        raise Rejected(message)


def _run(args, *, cwd, error, limit, data=b"", timeout=45):
    env = {k: os.environ[k] for k in ("HOME", "PATH", "GH_CONFIG_DIR", "SystemRoot", "TEMP", "TMP")
           if k in os.environ}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="https", GH_HOST="github.com", GH_PROMPT_DISABLED="1",
               GH_NO_UPDATE_NOTIFIER="1", LC_ALL="C")
    # A hard per-file limit also applies to Git's temporary pack, before any
    # post-fetch validation. A private bare repository never gets a checkout.
    if os.name == "posix":
        args = ["/usr/bin/prlimit", f"--fsize={PACK_LIMIT}:{PACK_LIMIT}", "--", *args]
    with tempfile.TemporaryFile(dir=cwd) as out, subprocess.Popen(
            args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.DEVNULL,
            start_new_session=True) as child:
        try:
            child.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                child.kill()
            raise
        _require(child.returncode == 0, error)
        out.seek(0)
        result = out.read(limit + 1)
        _require(len(result) <= limit, SIZE)
        return result


def _api(directory, path, error):
    data = _run(["gh", "api", "--hostname", "github.com", "repos/" + path],
                cwd=directory, error=error, limit=12*1024*1024)
    return json.loads(data)


def _git(directory, *args, data=b"", limit=4096, error=ACCESS, timeout=45):
    return _run(["git", "--no-replace-objects", "-c", "core.hooksPath=" + os.devnull,
                 "-c", "core.fsmonitor=false", "-c", "http.followRedirects=false",
                 "-c", "fetch.unpackLimit=1", "-c", "fetch.fsckObjects=true",
                 "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                 *args], cwd=directory, data=data, limit=limit, error=error, timeout=timeout)


def _check_tree(entries):
    total = count = 0
    for entry in entries:
        name = entry["path"]
        _require(isinstance(name, str) and len(name) <= 512 and "\x7f" not in name, FILES)
        try:
            wire.check(name.casefold())
        except ValueError:
            raise Rejected(FILES) from None
        if entry["type"] == "tree" and entry["mode"] == "040000":
            continue
        _require(entry["type"] == "blob" and entry["mode"] in ("100644", "100755"), FILES)
        lower = name.rsplit("/", 1)[-1].casefold()
        _require(not ((lower.startswith(".env") and lower != ".env.example")
                      or lower in {".npmrc", ".netrc", "credentials.json", "secrets.json", "id_rsa", "id_ed25519"}
                      or lower.endswith((".pem", ".key", ".p12", ".pfx", ".dump"))),
                 "Remove sensitive files from the repository before importing it.")
        _require(type(entry["size"]) is int and entry["size"] >= 0, SIZE)
        total += entry["size"]
        count += 1
        _require(count <= 5000 and total <= wire.MAX, SIZE)
    _require(count, "This repository has no files yet. Add a file on GitHub and try again.")


def _entries(raw):
    for item in raw.split(b"\0"):
        if item:
            header, name = item.split(b"\t", 1)
            mode, kind, _, size = header.decode("ascii").split()
            yield dict(mode=mode, type=kind, path=name.decode("utf-8"), size=int(size) if kind == "blob" else None)


def _snapshot(directory, slug):
    meta = _api(directory, slug, ACCESS)
    canonical, base = meta["full_name"], meta["default_branch"]
    if slug.casefold() == "amtronics/foundry":
        import foundry_remote
        foundry_remote.validate_repo(meta)
    _require(isinstance(canonical, str) and SLUG.fullmatch(canonical)
             and canonical.lower() == slug.lower(), "Repository moved. Paste its current GitHub link.")
    _require(isinstance(base, str) and 0 < len(base) <= 180 and ".." not in base
             and all(PART.fullmatch(p) and not p.endswith((".", ".lock")) for p in base.split("/")),
             "Foundry cannot import this default branch name.")
    ref = _api(directory, canonical + "/git/ref/heads/" + base, BRANCH)
    pin = ref["object"]["sha"]
    _require(ref["ref"] == "refs/heads/" + base and ref["object"]["type"] == "commit"
             and isinstance(pin, str) and SHA.fullmatch(pin), BRANCH)
    # Check the precise snapshot before downloading blobs. Historical repo
    # size is not a useful bound for a shallow import.
    tree = _api(directory, canonical + "/git/trees/" + pin + "?recursive=1", BRANCH)
    _require(tree["truncated"] is False, SIZE)
    _check_tree(tree["tree"])
    _git(directory, "init", "--quiet", "--bare", "--template=")
    _git(directory, "fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules",
         "--no-auto-maintenance", "--", "https://github.com/" + canonical + ".git",
         "refs/heads/" + base + ":refs/heads/snapshot", timeout=120)
    _require(_git(directory, "rev-parse", "--verify", "refs/heads/snapshot").strip() == pin.encode(), MOVED)
    _require(_git(directory, "rev-list", "--count", pin).strip() == b"1", MOVED)
    _check_tree(_entries(_git(directory, "ls-tree", "-rlz", "--full-tree", pin, limit=12*1024*1024)))
    pack = _git(directory, "pack-objects", "--stdout", "--revs", data=(pin + "\n").encode(),
                limit=PACK_LIMIT, timeout=90)
    _require(pack.startswith(b"PACK"), "Git could not prepare the repository snapshot.")
    return dict(slug=canonical, base=base, commit=pin, pack=base64.b64encode(pack).decode("ascii"))


def fetch(slug):
    """Authenticated, read-only RPC. Revalidate even if the dashboard already checked the link."""
    try:
        _require(isinstance(slug, str) and SLUG.fullmatch(slug)
                 and slug.split("/")[1].lower() not in (".", "..", ".git", "project.json"),
                 "Invalid GitHub repository name.")
        with tempfile.TemporaryDirectory(prefix="foundry-import-") as directory:
            return _snapshot(directory, slug)
    except Rejected as exc:
        return {"error": str(exc)}
    except subprocess.TimeoutExpired:
        return {"error": "GitHub import timed out. Please retry."}
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.SubprocessError):
        return {"error": "Foundry could not read this GitHub snapshot. Check repository access and retry."}
