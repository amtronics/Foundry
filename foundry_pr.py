"""Check and submit a change to Foundry itself, independently of the product queue."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


REPO = "amtronics/Foundry"
REPO_ID = 1513953646
OWNER_ID = 72359346
URL = f"https://github.com/{REPO}"
ZERO = "0" * 40


class Blocked(Exception):
    pass


def git(*args):
    return subprocess.check_output(["git", *args], text=True).rstrip("\n")


def api(path="", payload=None):
    command = ["gh", "api", "--hostname", "github.com", "repos/" + REPO + path]
    if payload is not None:
        command += ["--method", "POST", "--input", "-"]
    return json.loads(subprocess.check_output(
        command, input=json.dumps(payload).encode() if payload else b"", timeout=60,
        env={**os.environ, "GH_PROMPT_DISABLED": "1"}))


def check_history(base, head):
    """A file removed in a later commit would still be published in Git history."""
    if git("merge-base", base, head) != base:
        raise Blocked("Update the topic branch from main before review.")
    if git("rev-parse", head + "^{tree}") == git("rev-parse", base + "^{tree}"):
        raise Blocked("No changes to review.")
    private = {"projects", ".cloud", ".env", ".venv", "node_modules", ".npmrc", ".netrc",
               "foundry-access.md", "id_rsa", "id_ed25519", "credentials.json"}
    for commit in git("rev-list", base + ".." + head).splitlines():
        for entry in git("ls-tree", "-rz", commit).split("\0"):
            if not entry:
                continue
            info, path = entry.split("\t", 1)
            parts = path.lower().split("/")
            if (info.split()[0] not in {"100644", "100755"} or private.intersection(parts)
                    or any(part.startswith(".env.") for part in parts)
                    or parts[-1].endswith((".pem", ".key", ".zip", ".p12", ".pfx"))):
                raise Blocked(f"Private or unsupported file in {commit[:10]}. Inspect history before retrying.")


def match_review(records, branch, base):
    if records == []:
        return None
    if not isinstance(records, list) or len(records) != 1:
        raise Blocked("Cannot identify a unique Foundry review.")
    pr = records[0]
    source, target = pr["head"], pr["base"]
    if (pr["state"] != "open" or pr["draft"] is not True or pr.get("merged")
            or source["repo"]["full_name"] != REPO or target["repo"]["full_name"] != REPO
            or source["ref"] != branch or target["ref"] != "main" or target["sha"] != base
            or type(pr["number"]) is not int or pr["number"] <= 0
            or pr["html_url"] != f"{URL}/pull/{pr['number']}"):
        raise Blocked("Existing review is closed, ready, or belongs to a different branch or base.")
    return pr


def clean_branch():
    branch = git("branch", "--show-current")
    if not re.fullmatch(r"codex/[a-z0-9][a-z0-9-]*", branch):
        raise Blocked("Use a dedicated codex/<topic> branch.")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise Blocked("Inspect and commit the intended changes first.")
    if (git("remote", "get-url", "--push", "--all", "origin") != URL + ".git"
            or git("remote", "get-url", "--all", "origin") != URL + ".git"):
        raise Blocked("Expected a single HTTPS origin for amtronics/Foundry.")
    for name in ("pre-commit", "pre-push"):
        hook = Path(git("rev-parse", "--git-path", "hooks/" + name))
        if not os.access(hook, os.X_OK) or hook.read_bytes() != (Path(".githooks") / name).read_bytes():
            raise Blocked("Install the Foundry hooks as described in README.md.")
    return branch, git("rev-parse", "HEAD")


def verified_base():
    repo = api()
    if (repo["full_name"] != REPO or repo["id"] != REPO_ID or repo["owner"]["id"] != OWNER_ID
            or repo["private"] is not False or repo["visibility"] != "public"
            or repo["default_branch"] != "main"):
        raise Blocked("Expected the registered public amtronics/Foundry repository on main.")
    return api("/git/ref/heads/main")["object"]["sha"]


def submit(branch, head, base):
    if verified_base() != base:
        raise Blocked("GitHub main moved. Fetch and recheck the change.")
    prior = match_review(api("/pulls?state=all&head=amtronics:" + branch), branch, base)
    ref = "refs/heads/" + branch
    tips = [item["object"]["sha"] for item in api("/git/matching-refs/heads/" + branch)
            if item["ref"] == ref]
    tip = tips[0] if tips else ZERO
    if (len(tips) > 1 or (prior and prior["head"]["sha"] != tip)
            or (not prior and tip not in (ZERO, head))):
        raise Blocked("Unexpected remote branch. Check for concurrent changes.")
    if clean_branch() != (branch, head):
        raise Blocked("The tested checkout changed during verification.")
    if tip != head:
        if tip != ZERO and git("merge-base", tip, head) != tip:
            raise Blocked("Remote draft has other changes.")
        subprocess.run(["git", "-c", "foundry.reviewHead=" + head,
                        "-c", "foundry.reviewParent=" + tip, "push", "--no-follow-tags",
                        "origin", head + ":" + ref], check=True)
    if verified_base() != base or api("/git/ref/heads/" + branch)["object"]["sha"] != head:
        raise Blocked("GitHub branch changed. Inspect before retrying.")
    if not prior:
        prior = api("/pulls", dict(head=branch, base="main", draft=True,
                                   title=git("log", "-1", "--format=%s", head),
                                   body="Foundry's Python test suite and dashboard syntax check passed "
                                        f"on the initial revision `{head}`. Awaiting human review."))
    verified = match_review([api(f"/pulls/{prior['number']}")], branch, base)
    if verified["number"] != prior["number"] or verified["head"]["sha"] != head:
        raise Blocked("GitHub review does not match the tested commit.")
    return verified["html_url"] + "/files"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true", help="Run offline checks against local main")
    args = parser.parse_args()
    os.chdir(Path(__file__).resolve().parent)
    branch, head = clean_branch()
    base = git("rev-parse", "refs/heads/main") if args.check_only else verified_base()
    check_history(base, head)
    subprocess.run([sys.executable, "-B", "-m", "unittest", "discover", "-v"], check=True)
    subprocess.run(["node", "--check", "ui/app.js"], check=True)
    if args.check_only:
        print("Local checks passed. No remote operation requested.")
    else:
        print(submit(branch, head, base))


if __name__ == "__main__":
    try:
        main()
    except (Blocked, OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError) as exc:
        sys.exit(f"Foundry review stopped. {exc}")
