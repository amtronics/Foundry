"""Export the exact reviewed change. Share checked Git objects with Foundry’s automatic draft publisher."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import factory as f
import repository


def _git(cwd, *args, data=None, objects=None):
    env = dict(PATH=os.environ["PATH"], GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    if objects:
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(objects)
    try:
        return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                               *args], cwd=cwd, input=data or b"", env=env, capture_output=True,
                              timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise f.Problem(f"Git {args[0]} failed. Check the local worktree and pinned base.") from error


def _prepare(p, files):
    """Build a temporary tree from reviewed bytes. No git add, hooks or local index changes."""
    work = repository.verify_tree(p)
    base = repository.baseline(work)
    commit = p["repository"]["commit"]
    objects = repository.primary(p) / ".git" / "objects"
    if objects.resolve() != objects:
        raise f.Problem("Git object storage is linked.")
    with tempfile.TemporaryDirectory(dir=f.folder(p["id"])) as tmp:
        def git(*args, data=None):
            return _git(tmp, *args, data=data, objects=objects)

        git("init", "--quiet", "--bare", "--template=")
        git("read-tree", commit)
        changes = []
        for item in repository.changes(base, files):
            name = item["path"]
            if any(part.startswith(("credentials", "secrets", "id_rsa", "id_ed25519", "id_ecdsa"))
                   for part in name.casefold().split("/")):
                raise f.Problem("Sensitive paths cannot be handed off.")
            mode = base[name][1] if name in base else "100644"
            sha = None
            if item["status"] != "deleted":
                sha = repository.blob(files[name])
                if git("hash-object", "-w", "--stdin", data=files[name]).decode().strip() != sha:
                    raise f.Problem("Git object mismatch.")
            changes.append(dict(path=name, mode=mode, type="blob", sha=sha))
        if changes:
            entries = "".join(f"{c['mode'] if c['sha'] else '0'} {c['sha'] or '0' * 40}\t{c['path']}\0"
                              for c in sorted(changes, key=lambda c: c["sha"] is not None))
            git("update-index", "-z", "--index-info", data=entries.encode())
        tree = git("write-tree").decode().strip()
        patch = git("diff", "--binary", "--no-ext-diff", "--no-textconv", "--no-renames",
                    "--no-color", commit, tree)
    return patch, changes, tree


def diff(p, files):
    return _prepare(p, files)[0].decode(errors="replace")


def _github(slug, resource, payload=None, method=None, *, timeout=60):
    cmd = ["gh", "api", "--hostname", "github.com", f"repos/{slug}/{resource}"]
    if payload is not None:
        cmd += ["--method", method or "POST", "--input", "-"]
    try:
        result = subprocess.run(cmd, input=json.dumps(payload).encode() if payload else b"",
                                env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"},
                                cwd=f.ROOT, capture_output=True, check=True, timeout=timeout)
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise f.Problem(f"GitHub {resource} failed. Check gh access and remote state before retrying.") from error


def upload_commit(slug, base_sha, parent_sha, title, tree_sha, files, changes, *, transport=None):
    """Upload the exact local tree against the pinned base, including deletions."""
    def api(path, data=None):
        return (transport or _github)(slug, path, data)

    parent = api("git/commits/" + base_sha)["tree"]["sha"]
    for change in changes:
        if change["sha"]:
            body = base64.b64encode(files[change["path"]]).decode()
            blob = api("git/blobs", dict(encoding="base64", content=body))
            if blob["sha"] != change["sha"]:
                raise f.Problem("Remote file differs from review. Stopped before branch creation.")
    tree = api("git/trees", dict(base_tree=parent, tree=changes))
    if tree["sha"] != tree_sha:
        raise f.Problem("Remote tree differs from review. Stopped before branch creation.")
    return api("git/commits", dict(message=title, tree=tree["sha"],
                                    parents=[parent_sha]))["sha"]


def _draft(manifest, files, changes):
    slug, base, head = manifest["slug"], manifest["base"], manifest["branch"]

    def api(path, data=None):
        return _github(slug, path, data)

    def check_base():
        if api(f"git/ref/heads/{base}")["object"]["sha"] != manifest["commit"]:
            raise f.Problem("Remote base changed. Re-check and review on the new base.")

    check_base()
    commit = upload_commit(slug, manifest["commit"], manifest["commit"], manifest["title"],
                           manifest["tree"], files, changes)
    # Uploading objects can take time. Recheck both sides before exposing a branch.
    check_base()
    with f.locked():
        current = f.status(f.load(manifest["project"]))
        if current["stage"] != "review" or current["version"] != manifest["version"]:
            raise f.Problem("Local review changed. Stopped before branch creation.")
    # POST a fresh ref only. There is deliberately no update, force, merge or deployment path.
    api("git/refs", dict(ref="refs/heads/" + head, sha=commit))
    try:
        pr = api("pulls", dict(title=manifest["title"], body=manifest["body"], draft=True,
                               head=head, base=base))
        if pr["draft"] is not True or pr["head"]["sha"] != commit or pr["base"]["sha"] != manifest["commit"]:
            raise f.Problem("Pull request changed during publication.")
        return pr["html_url"]
    except (f.Problem, KeyError) as error:
        raise f.Problem(f"Branch {head} was created. Inspect GitHub before retrying the draft PR.") from error


def handoff(key, version, draft_pr=False):
    with f.locked():
        p = f.load(key)
        check = p.get("check") or {}
        if (p["template"] != "repository" or p["stage"] != "review"
                or (p.get("run") or {}).get("state") != "review" or check.get("passed") is not True):
            raise f.Problem("A verified repository awaiting human review is required.")
        current = f.status(p)
        files = f.snapshot(key)
        revision = f.digest(files)
        if (current["version"] != version or current["stage"] != "review"
                or revision != current["revision"] or revision != check.get("revision")):
            raise f.Problem("Stale approval or source change. Verify and review again.")
        patch, changes, tree = _prepare(p, files)
        if not changes:
            raise f.Problem("No changes from the pinned base to hand off.")
        repo = p["repository"]
        title = f"Foundry update for {key} ({revision[:10]})"
        body = (f"{len(changes)} changed paths from `{repo['commit']}`.\n\n"
                f"{check['count']} tests passed. {len(check.get('skipped', []))} checks or groups skipped.\n\n"
                f"Reviewed source `{revision}`. See the local Foundry report for scope and limitations.")
        manifest = dict(project=key, version=version, slug=repo["slug"], base=repo["base"],
                        commit=repo["commit"], branch=repo["branch"], revision=revision, tree=tree,
                        paths=[c["path"] for c in changes], patch_sha256=hashlib.sha256(patch).hexdigest(),
                        title=title, body=body)
        dest = Path(tempfile.mkdtemp(dir=f.folder(key), prefix="handoff-" + revision[:10] + "-"))
        f.atomic(dest / "changes.patch", patch)
        f.atomic(dest / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode())
        f.atomic(dest / "pull-request.md", f"# {title}\n\n{body}\n".encode())
    result = {"directory": str(dest), "revision": revision}
    if draft_pr:
        result["draft"] = _draft(manifest, files, changes)
        f.atomic(dest / "draft.json", (json.dumps(result, indent=2) + "\n").encode())
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("key")
    parser.add_argument("--version", required=True)
    parser.add_argument("--draft-pr", action="store_true", help="Explicitly authorize a new branch and draft PR.")
    try:
        print(json.dumps(handoff(**vars(parser.parse_args())), indent=2))
    except (f.Problem, KeyError, OSError, ValueError) as error:
        sys.exit(str(error))
