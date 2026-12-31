"""Offline tests with disposable Git objects. No GitHub or network access."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import backend as b


class BackendTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(b, "ROOT", root))
        self.task = "voiceos-000000123abc"
        self.cache = root / "voiceos.git"
        self.cache.mkdir()
        self.orig = b._git
        self.enterContext(patch.object(b, "_api", side_effect=self.api))
        self.enterContext(patch.object(b, "_git", side_effect=self.git))
        self.remote, self.pr, self.pushes = None, [], []
        self.main_private = True
        self.files = {"src/main.ts": b"test\n", "package.json": b"{}\n",
                      ".github/workflows/ci.yml": b"protected\n", "tests/main.ts": b"test\n"}
        b._git(self.cache, "init", "--bare", "--initial-branch=main")
        b._git(self.cache, "remote", "add", "origin", b.ORIGIN)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            index = Path(tmp) / "index"
            for name, data in {**self.files, ".gitignore": b"node_modules/\n"}.items():
                oid = b._one(self.cache, "hash-object", "-w", "--stdin", data=data)
                b._git(self.cache, "update-index", "--add", "--cacheinfo", "100644", oid, name, index=index)
            tree = b._one(self.cache, "write-tree", index=index)
        self.base = b._one(self.cache, "commit-tree", tree, "-m", "initial")
        self.main = self.base
        b._git(self.cache, "update-ref", "refs/remotes/origin/main", self.main)
        self.tree = b.checkout(self.task, self.base)

    def git(self, path, *args, **kwargs):
        if args[0] == "fetch":
            return b""
        if args[0] == "ls-remote":
            return f"{self.remote}\t{args[-1]}\n".encode() if self.remote else b""
        if "push" in args:
            sha, ref = args[-1].split(":")
            self.assertEqual(ref, "refs/heads/codex/foundry-" + self.task)
            self.assertIn("--force-with-lease=" + ref + ":", args)
            self.assertIsNone(self.remote)
            self.remote = sha
            self.pushes.append(sha)
            return b""
        return self.orig(path, *args, **kwargs)

    def api(self, suffix="", body=None):
        if suffix == "":
            return dict(full_name=b.SLUG, private=self.main_private, archived=False, default_branch="main")
        if suffix == "/git/ref/heads/main":
            return {"ref": "refs/heads/main", "object": dict(type="commit", sha=self.main)}
        if suffix.startswith("/pulls?"):
            return self.pr
        self.assertEqual(suffix, "/pulls")
        self.assertTrue(body["draft"])
        repo = dict(full_name=b.SLUG)
        self.pr = [dict(number=1, state="open", draft=True,
                        head=dict(repo=repo, ref=body["head"], sha=self.remote),
                        base=dict(repo=repo, ref=body["base"], sha=self.main),
                        html_url="https://github.com/amtronics/VoiceOS/pull/1")]
        return self.pr[0]

    def test_pinned_checkout_edit_and_amend(self):
        self.assertTrue(b.ready())
        self.assertEqual(b.head(), self.base)
        self.assertEqual(b.commit(self.task, self.base, self.files), self.base)
        files = {**self.files, "src/main.ts": b"new\n", "src/new.ts": b"new\n"}
        sha = b.commit(self.task, self.base, files)
        self.assertNotEqual(sha, self.base)
        self.assertEqual((self.tree / ".gitignore").read_bytes(), b"node_modules/\n")
        self.assertEqual(b.checkout(self.task, self.base), self.tree)
        self.assertEqual(b.commit(self.task, self.base, files), sha)
        self.assertIn("+new", b.diff(self.task, self.base, sha))
        del files["src/main.ts"]
        amended = b.commit(self.task, self.base, files)
        self.assertNotEqual(amended, sha)
        self.assertEqual(b._one(self.tree, "rev-parse", "HEAD^"), self.base)
        self.assertEqual(b.commit(self.task, self.base, self.files), self.base)

    def test_invalid_changes_and_local_drift(self):
        for path in ("../other", ".git/config", "deploy/env", "src/.env", "tests/key.pem",
                     "nested/AGENTS.md", ".github/workflows/ci.yml", "package.json", "a/b\\c"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                b.commit(self.task, self.base, {**self.files, path: b"forbidden"})
        with self.assertRaises(ValueError):
            b.commit(self.task, self.base, {"src/main.ts": b"only"})
        (self.tree / "stray").write_text("untracked")
        with self.assertRaises(ValueError):
            b.checkout(self.task, self.base)
        self.main_private = False
        self.assertFalse(b.ready())

    def test_draft_guards_and_idempotence(self):
        sha = b.commit(self.task, self.base, {**self.files, "src/main.ts": b"fixed\n"})
        args = (self.task, self.base, sha, "private title", "private evidence")
        reports = b.ROOT / "reports"
        reports.mkdir()
        report = reports / (self.task + ".json")
        for rev, passed in ((self.base, True), (sha, False)):
            report.write_text(json.dumps(dict(revision=rev, passed=passed)))
            with self.assertRaises(ValueError):
                b.publish(*args)
        report.write_text(json.dumps(dict(revision=sha, passed=True)))
        self.main = "d" * 40
        with self.assertRaises(ValueError):
            b.publish(*args)
        self.main = self.base
        self.remote = "c" * 40
        with self.assertRaises(ValueError):
            b.publish(*args)
        self.assertFalse(self.pushes)
        self.remote = None
        self.assertTrue(b.publish(*args).endswith("/pull/1"))
        self.assertTrue(b.publish(*args).endswith("/pull/1"))
        self.assertEqual(self.pushes, [sha])
        self.pr[0]["draft"] = False
        with self.assertRaises(ValueError):
            b.publish(*args)
        with self.assertRaises(ValueError):
            b.commit(self.task, self.base, self.files)


if __name__ == "__main__":
    unittest.main()
