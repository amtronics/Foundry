"""Run recovery and gate tests with real app snapshots and a controllable clock."""
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import crew
import factory as f
from tests.test_factory import SAMPLES


class RunTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory(dir=f.ROOT))
        self.enterContext(patch.object(f, "PROJECTS", Path(temp)))
        self.key = "product"
        f.create(self.key, "python", "Double a number.")

    def load(self):
        return f.load(self.key)

    def init(self, **changes):
        crew.control(self.load(), "init", changes)

    def dispatch(self):
        return {job["id"]: job for job in crew.dispatch(self.key)["jobs"]}

    def handoff(self, job, action="finish", note="Checked"):
        crew.handoff(self.load(), action, job["id"], job["lease"], note)

    def writers(self):
        self.handoff(self.dispatch()["plan"], note="Implement double(x) and check 3 gives 6.")
        return self.dispatch()

    def reviewers(self):
        jobs = self.writers()
        for name, text in SAMPLES["python"].items():
            role = "tests" if name.startswith("test") else "build"
            (Path(jobs[role]["workdir"]) / name).write_text(text)
        (Path(jobs["build"]["workdir"]) / "README.md").write_text("Usage and limitations.")
        for job in jobs.values():
            self.handoff(job)
        return self.dispatch()

    def test_expiry_and_renewal(self):
        self.init(minutes=1)
        start = crew.now()
        job = self.dispatch()["plan"]
        with patch.object(crew, "now", return_value=start + timedelta(seconds=40)):
            self.handoff(job, "heartbeat", "Clarifying contract")
        with patch.object(crew, "now", return_value=start + timedelta(seconds=70)):
            self.assertFalse(self.dispatch())
        with patch.object(crew, "now", return_value=start + timedelta(seconds=110)):
            view = f.status(self.load())
            self.assertEqual(view["run"]["tasks"][0]["state"], "ready")
            next_job = self.dispatch()["plan"]
            self.assertNotEqual(job["lease"], next_job["lease"])
            with self.assertRaises(f.Problem):
                self.handoff(job)
            self.handoff(next_job)

    def test_late_changes_survive_a_stale_merge(self):
        self.init()
        job = self.writers()["build"]
        target = f.folder(self.key) / "app" / "main.py"
        target.write_text("User edit")
        (Path(job["workdir"]) / "main.py").write_text("Worker edit")
        with self.assertRaisesRegex(f.Problem, "changed"):
            self.handoff(job)
        self.assertEqual(target.read_text(), "User edit")

    def test_one_slot_and_private_reservations(self):
        self.init(parallel=1)
        jobs = self.writers()
        self.assertEqual(list(jobs), ["build"])
        self.assertEqual(self.dispatch(), {})
        public = json.dumps(f.status(self.load()))
        self.assertNotIn(jobs["build"]["lease"], public)
        self.assertNotIn("lease_hash", public)
        self.assertNotIn("directory", public)
        self.handoff(jobs["build"])
        self.assertEqual(list(self.dispatch()), ["tests"])

    def test_review_rejection_revokes_sibling_and_reopens_work(self):
        self.init()
        jobs = self.reviewers()
        self.handoff(jobs["review"], "reject", "Handle an empty cart")
        with self.assertRaises(f.Problem):
            self.handoff(jobs["security"])
        self.assertIsNone(self.load()["check"])
        jobs = self.dispatch()
        self.assertIn("Handle an empty cart", jobs["tests"]["prompt"])
        self.assertEqual(set(jobs), {"build", "tests"})

    def test_limits_and_legacy_bypass(self):
        self.init(min_tests=2, budget=6)
        with self.assertRaises(f.Problem):
            f.start(self.key, "Manual bypass")
        self.assertFalse(self.reviewers())
        self.assertIn("at least 2", self.load()["check"]["log"])
        self.dispatch()
        self.assertEqual(self.load()["run"]["used"], 6)
        with self.assertRaises(f.Problem):
            f.verify(self.key)
        with self.assertRaises(f.Problem):
            f.submit(self.key, "Manual bypass")

    def test_review_bound_to_source_and_revision_archived(self):
        self.init()
        jobs = self.reviewers()
        for job in jobs.values():
            self.handoff(job)
        app = f.folder(self.key) / "app"
        (app / "README.md").write_text("Later edits")
        self.assertFalse(self.dispatch())
        self.assertFalse(self.load()["check"])
        self.assertIn("changed", self.load()["run"]["reason"])
        self.assertEqual(set(self.dispatch()), {"build", "tests"})
        f.revise(self.key, "Also support negative integers.")
        project = f.status(self.load())
        self.assertIsNone(project["run"])
        self.assertEqual(project["history"][0]["state"], "superseded")
        self.init()
        plan = self.dispatch()["plan"]["prompt"]
        self.assertIn("negative integers", plan)
        self.assertIn("Implement double", plan)

    def test_budget_exhaustion_and_recovery(self):
        self.init(budget=6)
        self.handoff(self.dispatch()["plan"], "fail")
        final = self.reviewers()
        self.assertEqual(list(final), ["review"])
        self.handoff(final["review"])
        self.assertEqual(self.load()["run"]["state"], "blocked")
        with self.assertRaises(f.Problem):
            crew.control(self.load(), "retry")
        crew.control(self.load(), "retry", {"budget": 7})
        self.handoff(self.dispatch()["security"])
        self.assertEqual(crew.dispatch(self.key)["state"], "review")
        actual = f.status(self.load())
        self.assertFalse(actual["releases"])
        f.approve(self.key, actual["version"])
        self.assertEqual(self.load()["run"]["state"], "released")

    def test_invalid_settings_fail_before_mutating(self):
        for field, value in (("budget", 5), ("parallel", True), ("minutes", 0), ("unknown", 2)):
            with self.assertRaises(f.Problem):
                self.init(**{field: value})
        self.assertEqual(self.load()["stage"], "queued")

    def test_repair_context_survives_pause_and_restart(self):
        self.init()
        jobs = self.reviewers()
        self.handoff(jobs["security"], "reject", "Do not log customer records")
        crew.control(self.load(), "pause")
        crew.control(self.load(), "resume")
        self.assertIn("Do not log customer records", self.dispatch()["build"]["prompt"])
