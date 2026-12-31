"""Deliver a completed repository review to a draft PR, independently of the agent leases."""
import argparse
import json
import re
import sys

import factory as f
import repo_handoff as handoff


def request(p):
    """Save intent in the same transition as the review, before any remote calls."""
    current = f.status(p)
    if current["stage"] != "review" or not p["check"]["passed"]:
        raise f.Problem("Only the current tested revision may be sent for review.")
    repo = current["repository"]
    prior = p.get("pull_request", {})
    pending = dict(state="pending" if repo["changes"] else "empty", revision=current["revision"],
                   run=p["run"]["id"], branch=repo["branch"])
    if prior.get("branch") == repo["branch"]:
        for field in ("head", "number"):
            if prior.get(field):
                pending[field] = prior[field]
    p["pull_request"] = pending
    return pending


def _checked(key, run):
    p = f.load(key)
    graph = p.get("run") or {}
    check = p.get("check") or {}
    if (p["template"] != "repository" or graph.get("id") != run or graph.get("state") != "review"
            or p["stage"] != "review" or not graph.get("tasks") or not check.get("passed")
            or not check.get("count") or any(t["state"] != "done" or not t["note"] for t in graph["tasks"])):
        raise f.Problem("Only a completed repository review with passing checks can open a pull request.")
    current = f.status(p)
    if current["stage"] != "review" or current["revision"] != check["revision"]:
        raise f.Problem("Stale local revision. Return the current source to verification.")
    return p, current["version"]


def _send(p, files, entries, tree, guard, *, existing_only=False, transport=None):
    r, ticket = p["repository"], p["pull_request"]
    slug, branch, base, pin = r["slug"], r["branch"], r["base"], r["commit"]
    if branch == base or not re.fullmatch(r"codex/[a-z0-9][a-z0-9-]*", branch):
        raise f.Problem("Unsafe destination branch.")
    head, number = ticket.get("head"), ticket.get("number")
    if number and (type(number) is not int or number < 1 or not head):
        raise f.Problem("Invalid saved pull request.")

    send = transport or handoff._github

    def api(path, payload=None):
        return send(slug, path, payload)

    def base_guard():
        if api("git/ref/heads/" + base)["object"]["sha"] != pin:
            raise f.Problem("GitHub base moved. Verify the change on the new base first.")

    def same_pr(pr, *, updating=False):
        if (pr.get("state") != "open" or pr.get("merged") or (updating and pr.get("draft") is not True) or
                pr["head"]["repo"]["full_name"] != slug or pr["head"]["ref"] != branch or
                pr["base"]["ref"] != base or pr["base"]["sha"] != pin or
                (number and number != pr["number"])):
            raise f.Problem("The existing PR is closed, ready for review, or targets a different branch or base.")

    base_guard()
    matches = api("pulls?state=all&head=" + slug.split("/")[0] + ":" + branch)
    if not isinstance(matches, list) or len(matches) > 1 or (number and not matches):
        raise f.Problem("Cannot identify a unique draft for this branch.")
    pr = matches[0] if matches else None
    if pr:
        same_pr(pr)
    refs = api("git/matching-refs/heads/" + branch)
    tips = [item["object"]["sha"] for item in refs if item["ref"] == "refs/heads/" + branch]
    tip = tips[0] if tips else None
    if len(tips) > 1 or (pr and pr["head"]["sha"] != tip):
        raise f.Problem("GitHub branch changed during review.")
    if tip:
        remote = api("git/commits/" + tip)
        # A prior attempt may have written the commit and lost its response.
        if remote["tree"]["sha"] == tree and (tip == head or
                [a["sha"] for a in remote["parents"]] == [head or pin]):
            pass
        elif tip == head and pr and number:
            same_pr(pr, updating=True)
            tip = None  # A new reviewed revision on our original open draft.
        else:
            raise f.Problem("Unexpected GitHub branch contents. No changes were pushed.")
    elif head:
        raise f.Problem("The recorded branch was removed. Check its pull request before retrying.")
    if existing_only and (not pr or not tip):
        raise f.Problem("No existing draft matches this review.")
    title = f"Review {p['id']} {r['mode']} changes ({len(entries)} files)"
    if not tip:
        guard()
        tip = handoff.upload_commit(slug, pin, head or pin, title, tree, files, entries, transport=send)
        base_guard()
        guard()
        if head:
            if api("git/ref/heads/" + branch)["object"]["sha"] != head:
                raise f.Problem("Head moved. Refusing to overwrite another contributor.")
            same_pr(api(f"pulls/{number}"), updating=True)
            send(slug, "git/refs/heads/" + branch, dict(sha=tip, force=False), method="PATCH")
        else:
            api("git/refs", dict(ref="refs/heads/" + branch, sha=tip))
    if not pr:
        base_guard()
        guard()
        check = p["check"]
        body = (f"Foundry verified {check['count']} tests on the initial revision. "
                f"{len(check.get('skipped', []))} check groups were deferred. "
                "See the Files changed tab for the proposed changes and Checks for current CI results.\n\n"
                "This draft is for human review. No merge or deployment is requested.")
        pr = api("pulls", dict(head=branch, base=base, title=title, body=body, draft=True))
    num = pr["number"]
    if type(num) is not int or num <= 0:
        raise f.Problem("Missing GitHub pull request number.")
    confirmed = api(f"pulls/{num}")
    same_pr(confirmed)
    url = f"https://github.com/{slug}/pull/{num}"
    if (confirmed["number"] != num or confirmed["html_url"] != url or confirmed["head"]["sha"] != tip
            or (transport and confirmed.get("draft") is not True)
            or api("git/commits/" + tip)["tree"]["sha"] != tree):
        raise f.Problem("GitHub draft does not match the verified tree.")
    return dict(state="open", revision=ticket["revision"], run=ticket["run"], branch=branch,
                number=num, url=url, head=tip, tree=tree, draft=confirmed["draft"])


def sync(key, run_id, *, existing_only=False, transport=None):
    """Reconcile remote state after interruptions. Never rerun the build or hold the queue lock over HTTP."""
    with f.locked():
        p, version = _checked(key, run_id)
        ticket = p.get("pull_request") or {}
        if not ticket and existing_only:
            ticket = request(p)
        if (ticket.get("run") != run_id or ticket.get("revision") != p["check"]["revision"]
                or ticket.get("branch") != p["repository"]["branch"]):
            raise f.Problem("The PR request does not belong to this review.")
        if ticket["state"] in ("empty", "open"):
            return ticket
        files = f.snapshot(key)
        if f.digest(files) != ticket["revision"]:
            raise f.Problem("Source changed after review.")
        _, entries, tree = handoff._prepare(p, files)
        if not entries:
            raise f.Problem("Nothing to publish.")

    def guard():
        with f.locked():
            if _checked(key, run_id)[1] != version:
                raise f.Problem("Local project changed while preparing the draft.")

    try:
        if p["repository"].get("profile") == "foundry":
            import foundry_source
            foundry_source.public_changes(p, files, entries)
        info = _send(p, files, entries, tree, guard, existing_only=existing_only, transport=transport)
    except (f.Problem, OSError, KeyError, TypeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, f.Problem) else "Unexpected response while verifying the GitHub draft."
        if not existing_only:
            with f.locked():
                current, latest = _checked(key, run_id)
                if latest == version:
                    current["pull_request"] = dict(ticket, state="blocked", reason=reason)
                    f.record(current, "review", "Draft pull request blocked. " + reason)
        raise f.Problem(reason) from exc
    with f.locked():
        current, latest = _checked(key, run_id)
        if latest != version:
            if current.get("pull_request") == info:
                return info
            raise f.Problem("Review changed. Inspect the remote draft before retrying.")
        current["pull_request"] = info
        f.record(current, "review", f"Verified GitHub PR #{info['number']} against the reviewed source")
        return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key")
    parser.add_argument("--expect-run", required=True)
    parser.add_argument("--existing-only", action="store_true", help="Link an existing exact draft without GitHub writes")
    args = parser.parse_args()
    try:
        print(json.dumps(sync(args.key, args.expect_run, existing_only=args.existing_only)))
    except (OSError, f.Problem, ValueError) as error:
        sys.exit(str(error))

