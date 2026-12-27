"""Exercise draft PR delivery with disposable worktrees and an in-memory GitHub transport."""
import base64
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import crew
import factory as f
import github_review as review
import repo_handoff
import repository


class GithubReviewTests(unittest.TestCase):
    slug = "example/widget"
    branch = "codex/example"
    link = "https://github.com/example/widget/pull/12"

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(dir=f.ROOT)))
        self.enterContext(patch.object(f, "PROJECTS", root))
        self.github = self.enterContext(patch.object(repo_handoff, "_github", side_effect=self.api))
        primary = f.folder("example") / "widget"
        primary.mkdir(parents=True)

        def git(*args):
            return repo_handoff._git(primary, *args).decode().strip()

        git("init", "-q", "--template=", "-b", "main")
        git("remote", "add", "origin", f"https://github.com/{self.slug}.git")
        (primary / "package.json").write_text('{"scripts":{"test":"node --test"}}\n')
        git("add", "package.json")
        git("-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "base")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.base = self.main = git("rev-parse", "HEAD")
        self.base_tree = git("rev-parse", "HEAD^{tree}")
        self.commits = {self.base: dict(tree=dict(sha=self.base_tree), parents=[])}
        self.head = None
        self.opened = False
        self.draft = True
        self.state = "open"
        self.writes = []
        work = primary.parent / "widget-worktrees/example"
        git("worktree", "add", "-qb", self.branch, str(work))
        repository.register("Example", "example", self.slug, "extend", "node", "Add a feature", existing="example")
        self.source = work / "lib.ts"

    def prepare(self, content="export const answer = 42;\n", *, active=False):
        if content:
            self.source.write_text(content)
        project = f.load("example")
        run = project["run"] = crew.make_run(crew.settings({}), project)
        run["used"] = len(run["tasks"])
        for task in run["tasks"]:
            task.update(state="done", note="Verified fixture", owner=task["role"] + "-test", attempts=1)
        self.run_id = run["id"]
        files = repository.snapshot(project)
        self.revision = f.digest(files)
        _, self.entries, self.tree = repo_handoff._prepare(project, files)
        project["check"] = dict(passed=True, revision=self.revision, count=2, skipped=[])
        if active:
            crew.save(project, "Completed all tasks")
            return
        run["state"] = "review"
        project.update(stage="review", review="Reviewed fixture")
        review.request(project)
        f.record(project, "review", "Test fixture ready")
        return project["pull_request"]

    def pr(self):
        def ref(name, sha):
            return dict(ref=name, sha=sha, repo=dict(full_name=self.slug))
        return dict(number=12, html_url=self.link, draft=self.draft, state=self.state,
                    merged=False, head=ref(self.branch, self.head), base=ref("main", self.main))

    def api(self, slug, resource, payload=None, method=None):
        self.assertEqual(slug, self.slug)
        if payload is not None:
            self.writes.append(resource)
        if resource == "git/ref/heads/main":
            return {"object": {"sha": self.main}}
        if resource == "git/ref/heads/" + self.branch:
            self.assertIsNotNone(self.head)
            return dict(ref="refs/heads/" + self.branch, object=dict(sha=self.head))
        if resource.startswith("git/commits/"):
            sha = resource.split("/")[-1]
            return dict(sha=sha, **self.commits[sha])
        if resource == "git/matching-refs/heads/" + self.branch:
            return [dict(ref="refs/heads/" + self.branch, object=dict(sha=self.head))] if self.head else []
        if resource == "pulls?state=all&head=example:" + self.branch:
            return [self.pr()] if self.opened else []
        if resource == "git/blobs":
            return dict(sha=repository.blob(base64.b64decode(payload["content"])))
        if resource == "git/trees":
            self.assertEqual(payload["base_tree"], self.base_tree)
            self.assertEqual(payload["tree"], self.entries)
            return dict(sha=self.tree)
        if resource == "git/commits":
            self.assertEqual(payload["parents"], [self.head or self.main])
            self.assertEqual(payload["tree"], self.tree)
            sha = f"{len(self.commits):040x}"
            self.commits[sha] = dict(tree=dict(sha=self.tree), parents=[dict(sha=payload["parents"][0])])
            return dict(sha=sha)
        if resource == "git/refs":
            self.assertIsNone(self.head)
            self.assertEqual(payload["ref"], "refs/heads/" + self.branch)
            self.head = payload["sha"]
            return dict(ref=payload["ref"], object=dict(sha=self.head))
        if resource == "git/refs/heads/" + self.branch:
            self.assertEqual(method, "PATCH")
            self.assertIs(payload["force"], False)
            self.assertEqual(self.commits[payload["sha"]]["parents"], [dict(sha=self.head)])
            self.head = payload["sha"]
            return dict(ref="refs/heads/" + self.branch, object=dict(sha=self.head))
        if resource == "pulls":
            self.assertFalse(self.opened)
            self.assertEqual((payload["head"], payload["base"]), (self.branch, "main"))
            self.assertIs(payload["draft"], True)
            self.opened = True
            return self.pr()
        if resource == "pulls/12":
            self.assertTrue(self.opened)
            return self.pr()
        self.fail(f"Unexpected GitHub call: {resource}")

    def sync(self):
        return review.sync("example", self.run_id)

    def test_dispatch_cli_automatically_opens_draft_on_final_review(self):
        self.prepare(active=True)
        self.assertNotIn("pull_request", f.load("example"))
        args = ["crew.py", "dispatch", "example", "--expect-run", self.run_id, "--limit", "2"]
        with patch("sys.argv", args), patch("sys.stdout", new_callable=StringIO) as stdout:
            crew.main()
        output = json.loads(stdout.getvalue())
        self.assertEqual(output["state"], "review")
        self.assertEqual(output["jobs"], [])
        self.assertEqual(output["pull_request"]["url"], self.link)
        self.assertTrue(output["pull_request"]["draft"])
        self.assertEqual(output["pull_request"], f.load("example")["pull_request"])
        self.assertEqual(self.writes.count("pulls"), 1)

    def test_creates_one_draft_and_repeated_delivery_is_local(self):
        self.assertEqual(self.prepare()["state"], "pending")
        result = self.sync()
        self.assertEqual(result["state"], "open")
        self.assertEqual((result["url"], result["number"]), (self.link, 12))
        self.assertEqual((result["head"], result["revision"]), (self.head, self.revision))
        self.assertEqual(f.load("example")["pull_request"], result)
        self.assertEqual(self.writes.count("pulls"), 1)
        self.github.reset_mock()
        self.assertEqual(self.sync(), result)
        self.github.assert_not_called()

    def test_no_diff_no_pr(self):
        self.assertEqual(self.prepare(content="")["state"], "empty")
        self.github.assert_not_called()

    def test_wrong_run_or_unreviewed_local_change_never_reaches_github(self):
        self.prepare()
        with self.assertRaises(f.Problem):
            review.sync("example", "superseded")
        self.source.write_text("local edit\n")
        with self.assertRaises(f.Problem):
            self.sync()
        self.github.assert_not_called()

    def test_remote_base_drift_blocks_publication(self):
        self.prepare()
        self.main = "b" * 40
        with self.assertRaises(f.Problem):
            self.sync()
        self.assertEqual(f.load("example")["pull_request"]["state"], "blocked")
        self.assertEqual(self.writes, [])

    def test_resume_interrupted_after_ref_creation(self):
        self.prepare()
        self.head = "d" * 40
        self.commits[self.head] = dict(tree=dict(sha=self.tree), parents=[dict(sha=self.base)])
        self.assertEqual(self.sync()["number"], 12)
        self.assertEqual(self.writes, ["pulls"])

    def test_feedback_fast_forwards_only_recorded_head(self):
        self.prepare()
        first = self.sync()
        self.prepare("export const answer = 43;\n")
        updated = self.sync()
        self.assertEqual(first["number"], updated["number"])
        self.assertNotEqual(first["head"], updated["head"])
        self.assertEqual(self.writes.count("pulls"), 1)
        self.assertEqual(self.writes.count("git/refs/heads/" + self.branch), 1)

    def test_unexpected_remote_work_is_never_overwritten(self):
        self.prepare()
        first = self.sync()
        self.prepare("export const answer = 43;\n")
        self.head = "c" * 40
        self.commits[self.head] = dict(tree=dict(sha="b" * 40), parents=[dict(sha=first["head"])])
        self.writes.clear()
        with self.assertRaises(f.Problem):
            self.sync()
        self.assertEqual(self.writes, [])
        self.assertEqual(f.load("example")["pull_request"]["state"], "blocked")

    def test_resume_after_remote_draft_but_before_local_record(self):
        self.prepare()
        self.head = "d" * 40
        self.commits[self.head] = dict(tree=dict(sha=self.tree), parents=[dict(sha=self.base)])
        self.opened = True
        self.assertEqual(self.sync()["url"], self.link)
        self.assertEqual(self.writes, [])

    def test_link_existing_only_can_link_but_never_modify_ready_for_review_pr(self):
        self.prepare()
        project = f.load("example")
        project.pop("pull_request")
        f.record(project, "review", "Legacy review fixture")
        with self.assertRaises(f.Problem):
            review.sync("example", self.run_id, existing_only=True)
        self.assertNotIn("pull_request", f.load("example"))
        self.head = "d" * 40
        self.commits[self.head] = dict(tree=dict(sha=self.tree), parents=[dict(sha=self.base)])
        self.opened = True
        self.draft = False
        result = review.sync("example", self.run_id, existing_only=True)
        self.assertEqual(result["url"], self.link)
        self.assertIs(result["draft"], False)
        self.assertEqual(f.load("example")["pull_request"], result)
        self.assertEqual(self.writes, [])
        self.prepare("export const answer = 43;\n")
        with self.assertRaises(f.Problem):
            self.sync()
        self.assertEqual(self.writes, [])
        self.assertEqual(f.load("example")["pull_request"]["state"], "blocked")

    def test_manual_closure_is_respected(self):
        self.prepare()
        self.sync()
        self.prepare("export const answer = 43;\n")
        self.state = "closed"
        self.writes.clear()
        with self.assertRaises(f.Problem):
            self.sync()
        self.assertEqual(self.writes, [])

    def test_pending_or_missing_review_does_not_publish(self):
        self.prepare()
        project = f.load("example")
        project["run"]["tasks"][-1]["state"] = "waiting"
        f.record(project, "review", "Incomplete review fixture")
        with self.assertRaises(f.Problem):
            self.sync()
        self.github.assert_not_called()
