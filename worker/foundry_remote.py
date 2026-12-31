"""Host-only GitHub transport. No caller-selected repository, command, merge or main write."""
import base64
import json
import re
import tempfile

import github_import as gh

SLUG = "amtronics/Foundry"
BRANCH = r"codex/foundry-task-[0-9a-f]{16}"
OID = r"[0-9a-f]{40}"
TITLE = r"Review foundry-dashboard (?:maintain|extend) changes \([1-9]\d{0,3} files\)"
ERROR = "Could not verify the Foundry GitHub destination."
READ = re.compile(
    rf"(?:git/ref/heads/(?:main|{BRANCH})|git/matching-refs/heads/{BRANCH}|git/commits/{OID}"
    rf"|pulls/[1-9]\d{{0,11}}|pulls\?state=all&head=amtronics:{BRANCH})"
)


def _require(condition):
    if not condition:
        raise ValueError("Unsupported Foundry GitHub operation.")


def validate_repo(meta):
    _require(meta.get("id") == 1513953646 and meta.get("full_name") == SLUG
             and meta.get("owner", {}).get("id") == 72359346
             and meta.get("default_branch") == "main" and meta.get("visibility") == "public"
             and meta.get("archived") is False)


def validate(path, payload, method):
    """The controller can transfer checked Git objects and open or advance only a task draft."""
    if payload is None:
        return _require(method is None and READ.fullmatch(path))
    _require(isinstance(payload, dict))
    if method == "PATCH":
        return _require(re.fullmatch("git/refs/heads/" + BRANCH, path)
                        and set(payload) == {"sha", "force"} and payload["force"] is False
                        and re.fullmatch(OID, payload["sha"]))
    _require(method is None)
    if path == "git/blobs":
        _require(set(payload) == {"encoding", "content"} and payload["encoding"] == "base64")
        return _require(len(base64.b64decode(payload["content"], validate=True)) <= 2 * 1024 * 1024)
    if path == "git/trees":
        _require(set(payload) == {"base_tree", "tree"} and re.fullmatch(OID, payload["base_tree"])
                 and isinstance(payload["tree"], list) and 0 < len(payload["tree"]) <= 5000)
        for item in payload["tree"]:
            _require(set(item) == {"path", "mode", "type", "sha"} and item["type"] == "blob"
                     and item["mode"] in ("100644", "100755")
                     and (item["sha"] is None or re.fullmatch(OID, item["sha"])))
            parts = gh.wire.check(item["path"]).casefold().split("/")
            _require(not any(part.startswith(".") for part in parts)
                     and not set(parts).intersection({"projects", "sessions", "secrets", "credentials", "deploy"}))
        return
    if path == "git/commits":
        return _require(set(payload) == {"message", "tree", "parents"} and re.fullmatch(TITLE, payload["message"])
                        and re.fullmatch(OID, payload["tree"]) and isinstance(payload["parents"], list)
                        and len(payload["parents"]) == 1 and re.fullmatch(OID, payload["parents"][0]))
    if path == "git/refs":
        return _require(set(payload) == {"ref", "sha"} and re.fullmatch("refs/heads/" + BRANCH, payload["ref"])
                        and re.fullmatch(OID, payload["sha"]))
    if path == "pulls":
        return _require(set(payload) == {"head", "base", "draft", "title", "body"}
                        and payload["base"] == "main" and payload["draft"] is True
                        and re.fullmatch(BRANCH, payload["head"]) and re.fullmatch(TITLE, payload["title"])
                        and isinstance(payload["body"], str) and len(payload["body"]) < 800)
    raise ValueError("Unsupported Foundry GitHub operation.")


def request(path, payload=None, method=None):
    validate(path, payload, method)
    with tempfile.TemporaryDirectory(prefix="foundry-review-") as tmp:
        # A renamed, transferred or recreated repository must not receive any source.
        validate_repo(gh._api(tmp, SLUG, ERROR))
        args = ["gh", "api", "--hostname", "github.com", "repos/" + SLUG + "/" + path]
        data = b""
        if payload is not None:
            args += ["--method", method or "POST", "--input", "-"]
            data = json.dumps(payload).encode()
        result = gh._run(args, cwd=tmp, data=data, error=ERROR, limit=12 * 1024 * 1024, timeout=40)
        return json.loads(result)
