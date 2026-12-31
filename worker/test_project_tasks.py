"""Exercise the real project and run stores with throwaway apps and Git worktrees."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock
import uuid

import factory as f
import project_tasks as tasks
import crew
import repo_checks
import repository
import templates_worker as worker
import voiceos
from tests import test_repository as fixtures
from test_templates_worker import worker as template_agent, simulated_verification


def body(project, mode="maintain", title="Task"):
    return dict(project=project, mode=mode, title=title, brief="Make one change to " + title,
                request_id=str(uuid.uuid4()))


def submit(key, mode="maintain", title="Task"):
    with f.locked():
        return tasks.change(body(key, mode, title))["id"]


def rows(key):
    return {r["id"]: r for r in tasks.board(f.load(key))}


def run(ask, count=20):
    for _ in range(count):
        if not worker.tick(ask, lambda: True):
            return
    raise AssertionError("Worker did not drain")


class ProjectTasks(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(f, "ROOT", root))
        self.enterContext(patch.object(f, "PROJECTS", root / "projects"))
        self.enterContext(patch.object(f, "run_tests", simulated_verification))
        f.create("Double", "python", "Double a number")
        run(template_agent)

    def test_scope_validation_dedup_and_cancellation(self):
        f.create("Other", "web", "Other")
        data = body("double")
        item = tasks.change(data)
        self.assertEqual(tasks.change(data), item)
        other = tasks.change(data | {"project": "other"})
        connected = tasks.change(data | {"project": tasks.CONNECTED})
        self.assertNotEqual(connected["id"], item["id"])
        for fields in ({"brief": "different"}, {"project": "../other"}, {"mode": "deploy"},
                       {"request_id": "wrong"}, {"extra": 1}, {"title": "  "}):
            with self.assertRaises(f.Problem):
                tasks.change(data | fields)
        with self.assertRaises(f.Problem):
            tasks.change(dict(project="other", **item), cancel=True)
        self.assertNotIn(data["request_id"], json.dumps(rows("double")))
        tasks.change(dict(project="double", **item), cancel=True)
        self.assertEqual(rows("double")[item["id"]]["status"], "cancelled")
        self.assertEqual(rows("other")[other["id"]]["status"], "queued")
        self.assertEqual(voiceos.workspace()["tasks"][0]["status"], "queued")
        self.assertEqual(tasks.change(data), item)
        with self.assertRaises(f.Problem):
            tasks.change(dict(project="double", **item), cancel=True)

    def test_initial_brief_can_be_cancelled_and_its_link_survives_claim(self):
        p = f.create("Cancel", "web", "Build a page")
        key = tasks.board(p)[0]["id"]
        tasks.change(dict(project="cancel", id=key), cancel=True)
        self.assertFalse(worker.has_work())
        self.assertEqual(rows("cancel")[key]["status"], "cancelled")
        p = f.create("New", "python", "Build another CLI")
        initial = tasks.board(p)[0]["id"]
        self.assertTrue(worker.tick(template_agent, lambda: True))
        self.assertEqual(rows("new")[initial]["status"], "running")
        run(template_agent)
        self.assertEqual(rows("new")[initial]["status"], "review")

    def test_verify_does_not_change_release_review_or_source(self):
        p = f.load("double")
        self.assertEqual(p["stage"], "review")
        source = f.snapshot("double")
        key = submit("double", "verify")
        agent = Mock(side_effect=AssertionError("Verify must never request an agent"))
        run(agent)
        after = f.load("double")
        for name in ("run", "stage", "review", "check", "releases"):
            self.assertEqual(p[name], after[name])
        self.assertEqual(source, f.snapshot("double"))
        self.assertEqual(rows("double")[key]["count"], 1)
        self.assertEqual(rows("double")[key]["status"], "passed")
        self.assertEqual(rows("double")[key]["checks"][0]["status"], "passed")

    def test_fifo_restarts_and_no_approval(self):
        first = submit("double", "extend", "First")
        second = submit("double", "maintain", "Second")
        third = submit("double", "verify", "Third")
        self.assertTrue(worker.tick(template_agent, lambda: True))
        self.assertEqual(rows("double")[first]["status"], "running")
        self.assertEqual(rows("double")[second]["status"], "queued")
        with self.assertRaises(f.Problem):
            tasks.change(dict(project="double", id=first), cancel=True)
        crew.control(f.load("double"), "pause")
        self.assertFalse(worker.has_work())
        self.assertEqual(rows("double")[first]["status"], "paused")
        crew.control(f.load("double"), "resume")
        run(template_agent)
        history = rows("double")
        self.assertEqual([history[x]["status"] for x in (first, second, third)], ["review","review","passed"])
        self.assertEqual(history[first]["title"], "First")
        self.assertTrue(history[first]["checks"])
        self.assertEqual(len(history[first]["agents"]), 5)
        self.assertEqual(history[second]["brief"], "Make one change to Second")
        self.assertFalse(f.load("double")["releases"])
        self.assertNotIn("lease_hash", json.dumps(history))
        self.assertNotIn("request_id", json.dumps(history))

    def test_failed_and_interrupted_verification(self):
        key = submit("double", "verify")
        with patch.object(f, "run_tests", side_effect=f.Problem("Suite failed")):
            run(None)
        self.assertEqual(rows("double")[key]["status"], "failed")
        key = submit("double", "verify")
        p = f.load("double")
        item = tasks.next_request(p)
        tasks.start(p, item)
        self.assertFalse(worker.has_work())
        item["until"] = "1999-12-10T00:00:00+00:00"
        f.record(p, p["stage"], "Simulated disconnection")
        run(None)
        self.assertEqual(rows("double")[key]["status"], "blocked")

    def test_changing_files_cannot_pass(self):
        key = submit("double", "verify")
        def change(p, files):
            (f.folder(p["id"]) / "app" / "main.py").write_text("different")
            return 1, "passing on old revision"
        with patch.object(f, "run_tests", change):
            run(None)
        self.assertEqual(rows("double")[key]["status"], "blocked")


class RegisteredProjects(unittest.TestCase):
    def setUp(self):
        example = fixtures.RepositoryTests()
        example.setUp()
        self.addCleanup(example.doCleanups)
        self.example = example
        self.enterContext(patch.object(f, "run_tests", simulated_verification))
        self.enterContext(patch.object(repo_checks, "check", self.check))
        p = f.load("example")
        p["run"] = crew.make_run(crew.settings({}), p)
        p = crew.control(p, "pause")
        p["check"] = self.check(p, f.snapshot("example"))
        f.record(p, "verified", "1 tests passed")

    def check(self, p, files):
        self.assertNotIn(".git", files)
        return dict(passed=True, count=1, revision=f.digest(files), log="passing",
                    steps=[dict(name="Node", status="passed")])

    def ask(self, root, prompt, writable):
        self.assertNotIn(".git", {f.name for f in root.rglob("*")})
        self.assertNotIn(str(self.example.root), prompt)
        self.assertIn("Directory: /task.", prompt)
        if "Act as Developer" in prompt:
            self.assertTrue(writable)
            (root / "lib.js").write_text("exports.answer = 42\n")
        elif "Act as QA engineer" in prompt:
            self.assertTrue(writable)
            (root / "lib.test.js").write_text("require('node:test')('answer',()=>{})")
        else:
            self.assertFalse(writable)
        return json.dumps(dict(decision="pass", note="Checked the assigned scope."))

    def test_held_registration_baseline_verification_and_new_worktrees(self):
        before = f.load("example")
        self.assertFalse(worker.has_work())
        self.assertEqual(tasks.board(before)[0]["title"], "Initial verification")
        read = submit("example", "verify", "Check")
        run(None)
        self.assertEqual(rows("example")[read]["status"], "passed")
        self.assertEqual(f.load("example")["run"], before["run"])
        one = submit("example", "maintain", "Fix answer")
        two = submit("example", "extend", "Next change")
        run(self.ask)
        history = rows("example")
        self.assertEqual(history[one]["status"], "review")
        self.assertEqual(history[two]["status"], "review")
        self.assertNotEqual(history[one]["branch"], history[two]["branch"])
        self.assertIn("Initial verification", [t["title"] for t in history.values()])
        self.assertEqual(len(history), 4)
        self.assertEqual((self.example.w / "lib.js").read_text(), "exports.answer = 40\n")
        self.assertEqual((self.example.root / "lib.js").read_text(), "exports.answer = 40\n")
        self.assertEqual(f.snapshot("example")["lib.js"], b"exports.answer = 42\n")
        self.assertEqual(f.load("example")["pull_request"]["state"], "pending")
        patch = tasks.saved_diff(f.load("example"), one)
        self.assertIn("+exports.answer = 42", patch["text"])
        self.assertEqual(patch["revision"], history[one]["verified_snapshot"])
        previous = repository.directory(f.load("example"), history[one]["branch"].removeprefix("codex/"))
        (previous / "lib.js").write_text("changed")
        with self.assertRaisesRegex(f.Problem, "changed"):
            tasks.saved_diff(f.load("example"), one)
        with self.assertRaises(f.Problem):
            tasks.saved_diff(f.load("example"), "../other")

    def test_unauthorized_edit_never_integrated(self):
        key = submit("example")
        def bad(root, prompt, writable):
            if writable:
                (root / "package.json").write_text("tampered")
            return self.ask(root, prompt, writable)
        run(bad)
        self.assertEqual(rows("example")[key]["status"], "blocked")
        self.assertEqual(f.snapshot("example")["package.json"], (self.example.root / "package.json").read_bytes())
        self.assertNotIn("pull_request", f.load("example"))

    def test_operator_pause_before_first_assignment_is_not_a_registration_hold(self):
        p = f.load("example")
        p.pop("run")
        p["check"] = None
        f.record(p, "queued", "Explicit new brief")
        crew.control(crew.control(p, "init"), "pause")
        key = submit("example", "verify", "Wait for resume")
        self.assertFalse(worker.has_work())
        self.assertEqual(rows("example")[key]["status"], "queued")
        self.assertTrue(any(t["status"]=="paused" for t in rows("example").values()))
