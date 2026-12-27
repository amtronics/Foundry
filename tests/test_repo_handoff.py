"""Handoff isolation and version pins using disposable Git fixtures and a fake GitHub transport."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import factory as f
import repo_handoff as handoff
import repository


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=f.ROOT)
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(f, "PROJECTS", Path(tmp.name)))
        self.github = self.enterContext(patch.object(handoff, "_github"))
        self.work = f.folder("example") / "project"
        self.work.mkdir(parents=True)
        self.git("init", "-q", "--template=", "-b", "main")
        self.git("remote", "add", "origin", "https://github.com/example/project.git")
        (self.work / "main.ts").write_text("original\n")
        self.git("add", "main.ts")
        self.git("-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").decode().strip()
        self.git("update-ref", "refs/remotes/origin/main", self.base)
        self.work = f.folder("example") / "project-worktrees" / "example"
        self.repo = dict(workdir=str(self.work), slug="example/project", mode="extend", profile="node",
                         base="main", branch="codex/example", commit=self.base)
        self.project = dict(id="example", template="repository", repository=self.repo, stage="review",
                            run=dict(state="review", tasks=[]), check=dict(passed=True, count=2, skipped=[]))
        repository.new_tree(self.project, "example")
        self.file = self.work / "main.ts"
        self.file.write_text("tested bytes\n")
        self.version = self.review()

    def git(self, *args):
        return handoff._git(self.work, *args)

    def snapshot(self):
        return repository.snapshot(self.project)

    def review(self):
        self.project["check"]["revision"] = f.digest(self.snapshot())
        f.atomic(f.folder("example") / "project.json", json.dumps(self.project).encode())
        return f.status(self.project)["version"]

    def test_export_contains_exact_binary_and_text_changes_and_preserves_index(self):
        (self.work / "extra.png").write_bytes(b"\0binary\n")
        self.git("add", "main.ts")
        (self.work / "extra.png").write_bytes(b"\0another\n")
        index = self.git("write-tree")
        path = Path(handoff.handoff("example", self.review())["directory"])
        manifest = json.loads((path / "manifest.json").read_text())
        data = (path / "changes.patch").read_bytes()
        self.assertEqual(index, self.git("write-tree"))
        self.assertEqual(manifest["paths"], ["extra.png", "main.ts"])
        self.assertEqual(manifest["patch_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(manifest["commit"], self.base)
        self.assertEqual(manifest["revision"], f.digest(self.snapshot()))
        self.assertIn("2 tests passed", (path / "pull-request.md").read_text())
        self.assertEqual(data.decode(), handoff.diff(self.project, self.snapshot()))
        self.git("read-tree", self.base)
        self.git("apply", "--cached", str(path / "changes.patch"))
        self.assertEqual(self.git("write-tree").decode().strip(), manifest["tree"])
        self.assertEqual(self.git("show", ":extra.png"), b"\0another\n")
        self.github.assert_not_called()

    def test_deletion_is_explicit_and_empty_changes_refused(self):
        self.file.unlink()
        self.assertIn("deleted file mode", handoff.diff(self.project, self.snapshot()))
        self.file.write_text("original\n")
        with self.assertRaisesRegex(f.Problem, "No changes"):
            handoff.handoff("example", self.review(), True)
        self.github.assert_not_called()

    def test_stale_approval_failed_check_pause_and_mutation_block_even_local_exports(self):
        for record, field, bad in [(self.project["check"], "passed", False),
                                   (self.project["run"], "state", "paused"),
                                   (self.project, "stage", "verified")]:
            with self.subTest(field=field), patch.dict(record, {field: bad}):
                version = self.review()
                with self.assertRaises(f.Problem):
                    handoff.handoff("example", version, True)
        self.review()
        with self.assertRaises(f.Problem):
            handoff.handoff("example", "old")
        self.file.write_text("edited since review\n")
        with self.assertRaises(f.Problem):
            handoff.handoff("example", self.version, True)
        self.github.assert_not_called()
        self.assertFalse(list(f.folder("example").glob("handoff-*")))

    def test_reject_unsafe_targets_even_with_valid_revision(self):
        for change in (dict(branch="main"), dict(branch="codex/wrong"), dict(slug="another/project"),
                       dict(branch="codex/../main"), dict(commit="f" * 40)):
            with self.subTest(change=change), patch.dict(self.repo, change), self.assertRaises(f.Problem):
                handoff.diff(self.project, self.snapshot())
        for name in (".github/workflows/release.yml", "config/.env.local", "secrets.json", "private.pem"):
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("protected")
            with self.subTest(name=name), self.assertRaises(f.Problem):
                handoff.diff(self.project, self.snapshot())
            path.unlink()
        self.file.chmod(0o755)
        with self.assertRaisesRegex(f.Problem, "mode"):
            handoff.diff(self.project, self.snapshot())

    def test_remote_drift_blocks_before_any_git_writes(self):
        self.github.return_value = {"object": {"sha": "e" * 40}}
        with self.assertRaisesRegex(f.Problem, "Remote base changed"):
            handoff.handoff("example", self.version, True)
        self.github.assert_called_once_with("example/project", "git/ref/heads/main", None)

    def test_late_source_change_prevents_remote_branch_creation(self):
        _, changes, tree = handoff._prepare(self.project, self.snapshot())

        def simulate_network(_slug, path, _payload):
            if path == "git/commits":
                self.file.write_text("concurrent change")
            return {"git/ref/heads/main": {"object": {"sha": self.base}},
                    "git/commits/" + self.base: {"tree": {"sha": "a" * 40}},
                    "git/blobs": {"sha": changes[0]["sha"]},
                    "git/trees": {"sha": tree}, "git/commits": {"sha": "d" * 40}}[path]

        self.github.side_effect = simulate_network
        with self.assertRaisesRegex(f.Problem, "Local review changed"):
            handoff.handoff("example", self.version, True)
        self.assertNotIn("git/refs", [call.args[1] for call in self.github.call_args_list])

    def test_explicit_draft_only_creates_a_new_branch_with_the_approved_tree(self):
        _, changes, tree = handoff._prepare(self.project, self.snapshot())
        url = "https://github.com/example/project/pull/12"
        commit = "d" * 40
        self.github.side_effect = [
            {"object": {"sha": self.base}}, {"tree": {"sha": "a" * 40}},
            {"sha": changes[0]["sha"]}, {"sha": tree}, {"sha": commit},
            {"object": {"sha": self.base}}, {},
            dict(draft=True, head=dict(sha=commit), base=dict(sha=self.base), html_url=url)]
        result = handoff.handoff("example", self.version, True)
        self.assertEqual(result["draft"], url)
        calls = [call.args for call in self.github.call_args_list]
        self.assertEqual(calls[3][2]["tree"], changes)
        self.assertEqual(calls[4][2]["parents"], [self.base])
        self.assertEqual(calls[6], ("example/project", "git/refs", dict(ref="refs/heads/codex/example", sha=commit)))
        self.assertEqual(calls[-1][1], "pulls")
        self.assertTrue(calls[-1][2]["draft"])
        self.assertEqual(calls[-1][2]["head"], "codex/example")
        self.assertEqual(calls[-1][2]["base"], "main")
