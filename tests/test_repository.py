"""Repository integration using local, disposable Git repositories and real workers' file boundaries."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import cloud_audit
import cloud_queue as queue
import crew
import factory as f
import repo_handoff
import repository as repo


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=f.ROOT))
        self.enterContext(patch.object(f, "PROJECTS", Path(tmp) / "projects"))
        self.root = f.folder("example") / "widget"
        self.root.mkdir(parents=True)
        self.git("init", "-q", "--template=", "-b", "main")
        self.git("remote", "add", "origin", "https://github.com/example/widget.git")
        (self.root / "lib.js").write_text("exports.answer = 40\n")
        (self.root / "package.json").write_text(json.dumps({"scripts":{"test":"node --test"}}))
        (self.root / ".env.example").write_text("PORT=\n")
        (self.root / ".gitignore").write_text("node_modules/\n.env\n")
        (self.root / "pnpm-workspace.yaml").write_text("packages: []\n")
        self.git("add", ".")
        self.git("-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "base")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.w = self.root.parent / "widget-worktrees/example"
        self.git("worktree", "add", "-qb", "codex/example", str(self.w))
        self.p = repo.register("Example", "example", "example/widget", "extend", "node",
                               "Change the answer to 42", existing="example")

    def git(self, *args, path=None):
        return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=path or self.root)

    def run_project(self, *, split=False):
        if split:
            self.p["repository"]["split"] = True
            f.record(self.p, "queued", "Separate DB and frontend")
        ticket = queue.begin()
        self.assertEqual(ticket["project"], "example")
        self.assertEqual(queue.begin(), {"action":"busy"})
        self.run_id = ticket["run"]
        self.finish(self.dispatch()["plan"], "Return 42 and check the result.")
        return ticket

    def dispatch(self):
        return {job["id"]: job for job in crew.dispatch("example", 2, self.run_id)["jobs"]}

    def finish(self, job, note="Inspected requested diff"):
        crew.handoff(f.load("example"), "finish", job["id"], job["lease"], note)

    def test_full_queue_session_real_checks_diff_and_review(self):
        ticket = self.run_project(split=True)
        with self.assertRaisesRegex(f.Problem, "superseded"):
            crew.dispatch("example", expect_run="another")
        first = self.dispatch()
        self.assertEqual(set(first), {"build", "tests"})
        build, qa = (Path(first[k]["workdir"]) for k in ("build", "tests"))
        self.assertNotEqual(build, qa)
        (build / "lib.js").write_text("exports.answer = 42\n")
        self.assertIn("40", (qa / "lib.js").read_text())
        (qa / "lib.test.js").write_text(
            'require("node:test")("answer", () => require("node:assert/strict").equal(require("./lib").answer, 42));')
        self.finish(first["tests"])
        self.finish(first["build"])
        second = self.dispatch()
        for key, name in [("frontend", "public/view.js"), ("database", "db/fixture.sql")]:
            file = Path(second[key]["workdir"]) / name
            file.parent.mkdir()
            file.write_text("/* fixture */\n")
            self.finish(second[key])
        self.assertEqual((self.w / "lib.js").read_text(), "exports.answer = 42\n")
        self.assertIn("40", (self.root / "lib.js").read_text())
        self.assertEqual(self.git("status", "--porcelain"), b"")
        reviewers = self.dispatch()
        self.assertEqual(set(reviewers), {"review", "security"})
        for job in reviewers.values():
            self.finish(job)
        self.assertEqual(self.dispatch(), {})
        status = f.status(f.load("example"))
        self.assertEqual(status["stage"], "review")
        self.assertEqual(status["check"]["count"], 1)
        self.assertEqual(status["check"]["revision"], status["revision"])
        self.assertEqual(len(status["repository"]["changes"]), 4)
        self.assertIn("lib.test.js", repo_handoff.diff(status, f.snapshot("example")))
        with self.assertRaises(f.Problem):
            f.approve("example", status["version"])
        receipt = queue.close("example", ticket["run"], ticket["start"])
        self.assertTrue(receipt["verified"])
        self.assertEqual(len(receipt["workers"]), 7)
        self.assertEqual(status["pull_request"]["state"], "pending")
        self.assertEqual(queue.begin()["action"], "pull_request")
        self.assertEqual(queue.begin()["action"], "busy")
        path = cloud_audit.audit("example", ticket["run"], "recheck")
        self.assertEqual(json.loads(path.read_bytes())["closed_run"], dict(receipt, start=ticket["start"]))
        with self.assertRaisesRegex(f.Problem, "already been used"):
            cloud_audit.audit("example", ticket["run"], "recheck")
        with self.assertRaises(f.Problem):
            cloud_audit.audit("example", ticket["run"], "../outside")
        with patch.object(queue, "read", return_value={"recent":[dict(receipt, tests=42)]}):
            with self.assertRaisesRegex(f.Problem, "disagree"):
                cloud_audit.audit("example", ticket["run"], "mismatch")
        (self.w / "lib.js").write_text("exports.answer = 43\n")
        self.assertEqual(f.status(f.load("example"))["stage"], "changed")

    def test_per_change_worktrees_and_shared_verification(self):
        self.p["brief"] = "Deliver a feature.\n- Adjust the answer\n- Document the new result"
        f.record(self.p, "queued", "Requested two changes")
        self.run_project(split=True)
        first = self.dispatch()
        self.assertEqual(list(first), ["change-1", "change-2"])
        one, two = first.values()
        paths = [Path(job["workdir"]) for job in (one, two)]
        self.assertNotEqual(*paths)
        for job, path in zip((one, two), paths):
            self.assertEqual(self.git("branch", "--show-current", path=path).decode().strip(), "codex/" + path.name)
            self.assertEqual(self.git("rev-parse", "HEAD", path=path).decode().strip(), self.p["repository"]["commit"])
            self.assertIn(job["id"], job["owner"])
        (paths[0] / "lib.js").write_text("exports.answer = 42\n")
        (paths[1] / "README.md").write_text("Get the answer")
        for name in ("extra.test.ts", "web/view.js", "db/migration.sql"):
            path = paths[0] / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("Wrong worker")
            with self.assertRaisesRegex(f.Problem, "ownership"):
                crew.handoff(f.load("example"), "finish", one["id"], one["lease"], "Wrong", one["agent"])
            path.unlink()
        for job in (two, one):
            crew.handoff(f.load("example"), "finish", job["id"], job["lease"], "Done", job["agent"])
        self.assertIn("42", (self.w / "lib.js").read_text())
        self.assertEqual((self.w / "README.md").read_text(), "Get the answer")
        self.assertEqual(self.git("status", "--porcelain"), b"")
        run = f.load("example")["run"]
        self.assertEqual(crew.task_for(run,"verify")["needs"], ["change-1","change-2","tests","frontend","database"])
        self.assertEqual(set(self.dispatch()), {"tests", "frontend"})

    def test_invalid_ownership_protected_paths_and_concurrent_edit(self):
        self.run_project()
        jobs = self.dispatch()
        path = Path(jobs["build"]["workdir"])
        (path / "extra.test.ts").write_text("not authorized")
        with self.assertRaisesRegex(f.Problem, "ownership"):
            self.finish(jobs["build"])
        (path / "extra.test.ts").unlink()
        (path / "lib.js").write_text("unmerged")
        (self.w / "lib.js").write_text("human change")
        with self.assertRaisesRegex(f.Problem, "changed"):
            self.finish(jobs["build"])
        self.assertEqual((self.w / "lib.js").read_text(), "human change")
        (self.w / "package.json").write_text("{}")
        with self.assertRaisesRegex(f.Problem, "Protected"):
            repo.snapshot(self.p)

    def test_links_staged_addition_ignored_secrets_and_pinned_base(self):
        (self.w / ".env").write_text("fixture only")
        (self.w / "new.ts").write_text("export const test=1")
        self.git("add","new.ts",path=self.w)
        files = repo.snapshot(self.p)
        self.assertIn("new.ts", files)
        self.assertIn(".env.example", files)
        self.assertNotIn(".env", files)
        (self.w / "shortcut").symlink_to(self.root / "lib.js")
        with self.assertRaises(f.Problem):
            repo.snapshot(self.p)
        (self.w / "shortcut").unlink()
        self.p["repository"]["commit"] = "f"*40
        with self.assertRaisesRegex(f.Problem, "pinned"):
            repo.verify_tree(self.p)

    def test_targeted_reservation_respects_other_sessions_and_hold(self):
        f.create("First", "python", "Preserve this queued project")
        self.assertEqual(queue.begin("example")["project"], "example")
        self.assertEqual(queue.begin("first"), {"action": "busy"})
        self.assertEqual(f.load("first")["stage"], "queued")
        self.assertNotIn("run", f.load("first"))

    def test_no_shell_or_workspace_confusion(self):
        for slug in ("../other", "one/two;echo", "file:///tmp/example", "--flag/one", "foo/a/../b"):
            with self.assertRaises(f.Problem):
                repo.register("No", "other", slug, "maintain", "node", "ignored")
        self.assertFalse(f.folder("other").exists())
        with self.assertRaises(f.Problem):
            repo.register("No", "example", "example/widget", "extend", "node", "overlap")
        self.p["repository"]["workdir"] = str(self.root)
        with self.assertRaises(f.Problem):
            repo.snapshot(self.p)

