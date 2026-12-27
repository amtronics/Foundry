"""Check Foundry's own PR safeguards with local history and synthetic GitHub records."""
from contextlib import chdir
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import foundry_pr as pr


HOOKS = Path(__file__).resolve().parents[1] / ".githooks"


class HistoryTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], text=True).strip()

    def commit(self):
        self.git("commit", "-qm", "test change")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file"))
        self.git("init", "-q", "--template=", "-b", "main")
        self.git("config", "--local", "user.name", "Test")
        self.git("config", "--local", "user.email", "test@example.invalid")
        Path("README.md").write_text("Original\n")
        self.git("add", "README.md")
        self.base = self.commit()
        Path("README.md").write_text("Updated\n")
        self.git("add", "README.md")
        self.head = self.commit()

    def test_only_nonempty_descendant(self):
        pr.check_history(self.base, self.head)
        with self.assertRaises(pr.Blocked):
            pr.check_history(self.head, self.base)
        self.git("read-tree", self.base)
        with self.assertRaises(pr.Blocked):
            pr.check_history(self.base, self.commit())

    def test_private_files_removed_before_push_still_block_history(self):
        blob = self.git("rev-parse", "HEAD:README.md")
        for name in ("projects/example/project.json", ".cloud/queue.json", ".env",
                     ".env.local", "keys/client.pem", "secret.key", "release.zip"):
            with self.subTest(name=name):
                self.git("update-index", "--add", "--cacheinfo", "100644", blob, name)
                self.commit()
                self.git("read-tree", self.head)
                Path("README.md").write_text(f"Updated with {name} omitted\n")
                self.git("add", "README.md")
                clean = self.commit()
                with self.assertRaises(pr.Blocked):
                    pr.check_history(self.head, clean)
                self.head = clean

    def test_symlinks_and_nested_repositories(self):
        for mode, oid in (("120000", self.git("rev-parse", "HEAD:README.md")), ("160000", self.base)):
            with self.subTest(mode=mode):
                parent = self.git("rev-parse", "HEAD")
                self.git("update-index", "--add", "--cacheinfo", mode, oid, "link")
                tip = self.commit()
                with self.assertRaises(pr.Blocked):
                    pr.check_history(parent, tip)
                self.git("read-tree", parent)
                self.commit()

    def test_local_hooks_and_interrupted_review(self):
        # Use a real local transport with synthetic GitHub metadata. Never contact GitHub.
        bare = Path(self.enterContext(TemporaryDirectory()))
        self.git("init", "-q", "--bare", "--template=", str(bare))
        self.git("remote", "add", "origin", str(bare))
        branch = "codex/topic"
        ref = "refs/heads/" + branch
        hook = Path(".git/hooks/pre-push")
        hook.parent.mkdir()
        hook.write_text(f'#!/bin/sh\nexec "{HOOKS}/pre-push" "$1" "{pr.URL}.git"\n')
        hook.chmod(0o755)
        gh = Path(".git/hooks/gh")
        gh.write_text('#!/bin/sh\necho "$APPROVED_TARGET"\n')
        gh.chmod(0o755)
        self.enterContext(patch.dict(os.environ, PATH=str(gh.parent.resolve()) + os.pathsep + os.environ["PATH"],
                                     APPROVED_TARGET="true"))
        self.assertNotEqual(subprocess.run([HOOKS / "pre-commit"], capture_output=True).returncode, 0)
        self.git("switch", "-qc", branch)
        subprocess.run([HOOKS / "pre-commit"], check=True)
        for dest in ("refs/heads/main", ref):
            denied = subprocess.run(["git", "push", "origin", "HEAD:" + dest], capture_output=True)
            self.assertNotEqual(denied.returncode, 0)
        self.assertEqual(self.git("ls-remote", "origin"), "")

        # Only an explicitly pinned root can seed an empty approved repository.
        self.git("config", "foundry.initialCommit", self.base)
        seed = ["git", "-c", "foundry.initialPush=" + self.base, "push", "origin",
                self.base + ":refs/heads/main"]
        with patch.dict(os.environ, APPROVED_TARGET="false"):
            self.assertNotEqual(subprocess.run(seed, capture_output=True).returncode, 0)
        self.assertEqual(self.git("ls-remote", "origin"), "")
        subprocess.run(seed, check=True, capture_output=True)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").split()[0], self.base)
        replacing = seed[:-1] + [self.head + ":refs/heads/main"]
        self.assertNotEqual(subprocess.run(replacing, capture_output=True).returncode, 0)

        records = []
        repo = dict(full_name=pr.REPO, id=pr.REPO_ID, owner={"id": pr.OWNER_ID},
                    default_branch="main", private=False, visibility="public")

        def github(path="", payload=None):
            tip = self.git("ls-remote", "origin", ref).split()
            if path == "":
                return repo
            if path == "/git/ref/heads/main":
                return {"object": {"sha": self.base}}
            if path == "/git/ref/heads/" + branch:
                return {"object": {"sha": tip[0]}}
            if path.startswith("/git/matching-refs/"):
                return [dict(ref=ref, object=dict(sha=tip[0]))] if tip else []
            if path.startswith("/pulls?"):
                return records
            if path == "/pulls":
                self.assertTrue(payload["draft"])
                records.append(dict(number=1, state="open", draft=True, html_url=pr.URL + "/pull/1",
                                    head=dict(repo=repo, ref=branch, sha=tip[0]),
                                    base=dict(repo=repo, ref="main", sha=self.base)))
                raise TimeoutError("lost response")
            self.assertEqual(path, "/pulls/1")
            return records[0]

        self.enterContext(patch.object(pr, "api", side_effect=github))
        self.enterContext(patch.object(pr, "clean_branch", return_value=(branch, self.head)))
        with patch.dict(os.environ, APPROVED_TARGET="false"), self.assertRaises(subprocess.CalledProcessError):
            pr.submit(branch, self.head, self.base)
        self.assertEqual(self.git("ls-remote", "origin", ref), "")
        with self.assertRaises(TimeoutError):
            pr.submit(branch, self.head, self.base)
        self.assertEqual(pr.submit(branch, self.head, self.base), pr.URL + "/pull/1/files")
        self.assertEqual(len(records), 1)
        self.assertEqual(self.git("ls-remote", "origin", ref), self.head + "\t" + ref)
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").split()[0], self.base)


class ReviewTests(unittest.TestCase):
    def test_repository_identity_and_visibility_are_pinned(self):
        repo = dict(full_name="amtronics/Foundry", id=1513953646, owner={"id": 72359346},
                    default_branch="main", private=False, visibility="public")
        for wrong in [dict(id=99), dict(owner={"id": 99}), dict(full_name="other/Foundry"),
                      dict(default_branch="other"), dict(private=True), dict(visibility="private")]:
            with self.subTest(wrong=wrong), patch.object(pr, "api", return_value=repo | wrong) as api:
                with self.assertRaises(pr.Blocked):
                    pr.verified_base()
                api.assert_called_once_with()

    def test_only_one_matching_open_draft(self):
        repo = {"full_name": "amtronics/Foundry"}
        branch, base = "codex/topic", "a" * 40
        draft = dict(number=1, html_url="https://github.com/amtronics/Foundry/pull/1",
                     state="open", draft=True, merged=False,
                     head=dict(repo=repo, ref=branch, sha="b" * 40),
                     base=dict(repo=repo, ref="main", sha=base))
        self.assertIsNone(pr.match_review([], branch, base))
        self.assertEqual(pr.match_review([draft], branch, base), draft)
        other = {"full_name": "someone/Foundry"}
        for records in ([draft, draft], [dict(draft, state="closed")], [dict(draft, draft=False)],
                        [dict(draft, head=dict(draft["head"], repo=other))],
                        [dict(draft, head=dict(draft["head"], ref="codex/other"))],
                        [dict(draft, base=dict(draft["base"], repo=other))],
                        [dict(draft, base=dict(draft["base"], ref="other"))],
                        [dict(draft, base=dict(draft["base"], sha="c" * 40))]):
            with self.subTest(records=records), self.assertRaises(pr.Blocked):
                pr.match_review(records, branch, base)
