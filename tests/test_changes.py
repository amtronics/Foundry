"""Per-change graph, handoff and conflict tests on isolated projects."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_queue
import crew
import factory as f
from tests.test_factory import SAMPLES


BRIEF = "Update the calculator.\n- Double the input\n- Document the command"


class ChangeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(dir=f.ROOT)))
        self.enterContext(patch.object(f, "PROJECTS", root / "projects"))
        f.PROJECTS.mkdir()
        self.app = f.folder("calc") / "app"

    def start(self, brief=BRIEF, **options):
        p = f.create("calc", "python", brief)
        crew.control(p, "init", options)
        return self.jobs()["plan"]

    def jobs(self):
        return {j["id"]: j for j in crew.dispatch("calc", 2)["jobs"]}

    def finish(self, job, note="Inspected", **kw):
        crew.handoff(f.load("calc"), "finish", job["id"], job["lease"], note,
                     kw.get("agent", job["agent"]))

    @staticmethod
    def view():
        return f.status(f.load("calc"))["run"]

    def test_disjoint_claims_and_combined_review(self):
        plan = self.start()
        self.assertIn("requested_changes", plan["prompt"])
        self.finish(plan, "Design double(x) and document the result")
        jobs = self.jobs()
        self.assertEqual(list(jobs), ["change-1", "change-2"])
        self.assertEqual(self.jobs(), {})
        a, b = jobs.values()
        for field in ("agent", "owner", "lease", "workdir"):
            self.assertNotEqual(a[field], b[field])
        for job in jobs.values():
            assigned = json.loads(job["prompt"].splitlines()[-1])["assigned_change"]
            self.assertEqual(assigned["id"], job["id"])
            self.assertNotIn(job["lease"], job["prompt"])
        (Path(a["workdir"]) / "main.py").write_text(SAMPLES["python"]["main.py"])
        (Path(b["workdir"]) / "README.md").write_text("Use double(x).")
        with self.assertRaisesRegex(f.Problem, "agent"):
            self.finish(a, agent=b["agent"])
        with self.assertRaisesRegex(f.Problem, "agent"):
            self.finish(b, agent=None)
        self.finish(b)
        qa = self.jobs()["tests"]
        (Path(qa["workdir"]) / "test_main.py").write_text(SAMPLES["python"]["test_main.py"])
        self.finish(qa)
        self.assertEqual(self.jobs(), {})
        self.assertIsNone(f.load("calc")["check"])
        self.finish(a)
        reviewers = self.jobs()
        self.assertEqual(set(reviewers), {"review", "security"})
        self.assertEqual(f.load("calc")["check"]["count"], 1)
        for job in reviewers.values():
            self.finish(job)
        self.assertEqual(crew.dispatch("calc")["state"], "review")
        run = self.view()
        self.assertEqual(crew.task_for(run, "verify")["needs"], ["change-1", "change-2", "tests"])
        self.assertEqual(run["used"], 7)
        self.assertEqual(crew.task_for(run, a["id"])["agent"], a["agent"])
        self.assertNotIn("lease_hash", json.dumps(run))
        f.revise("calc", "1. Display precision\n2. Include a usage example")
        ticket = cloud_queue.begin()
        self.assertEqual(ticket["action"], "coordinate")
        self.assertEqual(crew.task_for(self.view(), b["id"])["change"]["summary"], "Include a usage example")
        self.assertEqual(f.load("calc")["history"][0]["tasks"][1]["agent"], a["agent"])

    def test_multiple_queued_requests_get_separate_agents_without_replaying_history(self):
        self.start("One feature.")
        f.revise("calc", "Previous revision")
        crew.control(f.load("calc"), "init")
        f.revise("calc", "Revise the documentation")
        f.revise("calc", "- Change output\n- Update the tutorial")
        ticket = cloud_queue.begin()
        self.assertEqual(ticket["action"], "coordinate")
        summaries = [t["change"]["summary"] for t in self.view()["tasks"] if t.get("change")]
        self.assertEqual(summaries, ["Revise the documentation", "Change output", "Update the tutorial"])
        self.assertNotIn("queued_feedback_start", f.load("calc"))
        self.assertEqual(len(f.load("calc")["history"]), 2)

    def test_unscoped_worker_cannot_edit_another_changes_declared_files(self):
        plan = self.start("A feature and docs")
        self.finish(plan, json.dumps({"contract": "Design", "changes": [
            {"summary": "Feature"}, {"summary": "Docs", "paths": ["README.md"]}]}))
        worker = self.jobs()["change-1"]
        (Path(worker["workdir"]) / "README.md").write_text("Sibling's file")
        with self.assertRaisesRegex(f.Problem, "ownership"):
            self.finish(worker)

    def test_planner_can_expand_prose_and_scope_exact_paths(self):
        plan = self.start("Please add doubling and documentation.")
        self.finish(plan, json.dumps({"contract": "double(x)", "changes": [
            {"summary": "Double", "paths": ["main.py"]}, {"summary": "Document", "paths": ["README.md"]}]}))
        self.assertEqual(f.load("calc")["plan"], "double(x)")
        a, b = self.jobs().values()
        for name in ("README.md", "test_main.py"):
            path = Path(a["workdir"]) / name
            before = path.read_bytes()
            path.write_text("unauthorized")
            with self.assertRaisesRegex(f.Problem, "ownership"):
                self.finish(a)
            path.write_bytes(before)
        self.assertEqual(b["change"]["paths"], ["README.md"])

    def test_declared_overlap_is_serialized(self):
        plan = self.start("Add two operators.")
        self.finish(plan, json.dumps({"contract": "Shared module", "changes": [
            {"summary": name, "paths": ["main.py"]} for name in ("double", "triple")]}))
        first = self.jobs()
        self.assertEqual(list(first), ["change-1", "tests"])
        job = first["change-1"]
        (Path(job["workdir"]) / "main.py").write_text("first")
        self.finish(job)
        second = self.jobs()["change-2"]
        self.assertEqual((Path(second["workdir"]) / "main.py").read_text(), "first")

    def test_undeclared_conflict_refuses_overwrite_and_retries_only_failed_change(self):
        self.finish(self.start())
        a, b = self.jobs().values()
        for job in (a, b):
            (Path(job["workdir"]) / "extra.py").write_text(job["id"])
        self.finish(a)
        with self.assertRaisesRegex(f.Problem, "changed"):
            self.finish(b)
        self.assertEqual((self.app / "extra.py").read_text(), "change-1")
        crew.handoff(f.load("calc"), "fail", b["id"], b["lease"], "Refresh conflict")
        jobs = self.jobs()
        self.assertNotIn(a["id"], jobs)
        retry = jobs[b["id"]]
        self.assertNotEqual(retry["agent"], b["agent"])
        with self.assertRaisesRegex(f.Problem, "lease"):
            self.finish(b)
        self.assertEqual((Path(retry["workdir"]) / "extra.py").read_text(), "change-1")

    def test_plan_does_not_drop_changes_or_expand_access(self):
        plan = self.start()
        for wrong in (["Only one"], [{"summary": "a", "paths": ["../escape"]}, "b"],
                      [{"summary": "a", "paths": ["test_main.py"]}, "b"],
                      [{"summary": "a", "role": "reviewer"}, "b"]):
            with self.assertRaises(f.Problem):
                self.finish(plan, json.dumps({"contract": "v1", "changes": wrong}))
        self.assertEqual(self.view()["tasks"][0]["state"], "claimed")
        self.assertEqual(self.view()["used"], 1)

    def test_budgets_block_oversized_splits_without_breaking_queue(self):
        f.create("calc", "python", "\n".join(f"- Change {i}" for i in range(12)))
        f.create("other", "python", "A normal brief")
        self.assertEqual(cloud_queue.begin()["project"], "other")
        self.assertEqual(self.view()["state"], "blocked")
        self.assertEqual(self.view()["used"], 0)
        self.assertEqual(self.view()["settings"]["budget"], 14)
        with self.assertRaises(f.Problem):
            crew.control(f.load("calc"), "retry")
        crew.control(f.load("calc"), "retry", {"budget": 17})
        self.assertEqual(list(self.jobs()), ["plan"])

    def test_pause_and_repair_revoke_old_workers(self):
        self.finish(self.start())
        a, b = self.jobs().values()
        crew.control(f.load("calc"), "pause")
        crew.control(f.load("calc"), "resume")
        for old in (a, b):
            with self.assertRaisesRegex(f.Problem, "lease"):
                self.finish(old)
        current = self.jobs()
        self.assertEqual(set(current), {a["id"], b["id"]})
        for job in current.values():
            self.finish(job)
        self.finish(self.jobs()["tests"])
        self.assertEqual(self.jobs(), {})  # starter verification fails
        repaired = self.jobs()
        self.assertEqual(set(repaired), set(current))
        for key, job in repaired.items():
            self.assertNotEqual(job["owner"], current[key]["owner"])
            self.assertIn("Verification failed", job["prompt"])
