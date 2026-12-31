"""Exercise the real scheduler and only disposable template trees. No model calls."""
from contextlib import nullcontext
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

if os.name == "nt":
    # Foundry uses Linux directory flock, replaced only in the single-process tests here.
    sys.modules.setdefault("fcntl", Mock())

import cloud_queue as queue
import crew
import factory as f
import templates_worker as w


def simulated_verification(project, files):
    if b'double' not in files['main.py'] or b'double' not in files['test_main.py']:
        raise f.Problem("Missing implementation or test.")
    return 1, "simulated verification"


def worker(cwd, prompt, writable):
    assert "Directory: /task." in prompt
    if "Act as Developer" in prompt:
        assert writable
        (cwd / "main.py").write_text("def double(n): return n*2")
        (cwd / "README.md").write_text("Import double from main.")
    elif "Act as QA engineer" in prompt:
        assert writable
        (cwd / "test_main.py").write_text("from main import double\nassert double(3) == 6")
    else:
        assert not writable
    return json.dumps({"decision": "pass", "note": "double(n) should return twice n."})


class TemplateTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(f, "PROJECTS", root / "projects"))
        f.PROJECTS.mkdir()
        if os.name == "nt":
            self.enterContext(patch.object(f, "locked", nullcontext))
        self.native = f.run_tests
        self.enterContext(patch.object(f, "run_tests", simulated_verification))

    def create(self):
        return f.create("double", "python", "Double a number")

    def test_idle_paused_and_repository_projects_skip_even_quota_probes(self):
        probe = Mock(side_effect=AssertionError("Should not probe"))
        self.assertFalse(w.tick(worker, probe))
        crew.control(crew.control(self.create(), "init"), "pause")
        repo = f.create("repo", "web", "placeholder")
        repo["template"] = "repository"
        f.record(repo, "queued", "Test repository")
        with patch.object(f, "snapshot", side_effect=AssertionError("Should not read files")):
            self.assertFalse(w.tick(worker, probe))
        self.assertFalse(queue.read()["current"])

    def test_end_to_end_without_auto_approval(self):
        self.create()
        calls = Mock(side_effect=worker)
        for _ in range(6):
            self.assertTrue(w.tick(calls, lambda: True))
        self.assertFalse(w.has_work())
        project = f.load("double")
        self.assertEqual(project["stage"], "review")
        self.assertEqual(project["check"]["count"], 1)
        self.assertFalse(project["releases"])
        self.assertEqual(calls.call_count, 5)
        self.assertEqual(project["run"]["used"], 6)
        self.assertEqual(queue.read()["recent"][0]["stage"], "review")

    def test_interruption_reclaims_with_fresh_staging_after_weekly_reset(self):
        self.create()
        self.assertFalse(w.tick(worker, lambda: False))
        self.assertFalse(f.load("double").get("run"))
        w.tick(worker, lambda: True)
        failed = []

        def interrupted(cwd, prompt, writable):
            failed.append(cwd)
            (cwd / "main.py").write_text("PARTIAL")
            raise RuntimeError("Usage limit")

        with self.assertRaisesRegex(RuntimeError, "Usage limit"):
            w.tick(interrupted, lambda: True)
        self.assertIsNone(queue.read()["current"])
        self.assertEqual(f.load("double")["run"]["used"], 1)
        self.assertNotIn(b"PARTIAL", f.snapshot("double")["main.py"])
        with patch.object(crew, "now", return_value=crew.now() + timedelta(days=8)):
            resumed = Mock(side_effect=worker)
            self.assertTrue(w.tick(resumed, lambda: True))
        self.assertNotEqual(resumed.call_args.args[0], failed[0])
        self.assertEqual(f.load("double")["run"]["used"], 2)

    def test_operator_revocation_and_expiry_are_authoritative(self):
        self.create()

        def pause(*args):
            with f.locked():
                crew.control(f.load("double"), "pause")
            raise RuntimeError("Usage limit")

        with self.assertRaises(RuntimeError):
            w.tick(pause, lambda: True)
        run = f.load("double")["run"]
        self.assertEqual((run["state"], run["used"]), ("paused", 1))
        crew.control(f.load("double"), "resume")

        def expire(*args):
            self.enterContext(patch.object(crew, "now", return_value=crew.now() + timedelta(hours=1)))
            return worker(*args)

        w.tick(expire, lambda: True)
        project = f.load("double")
        self.assertFalse(project["plan"])
        self.assertEqual(project["run"]["used"], 2)

    def test_no_raw_test_execution_or_unauthorized_handoff(self):
        self.create()
        with patch.object(f, "run_tests", self.native), self.assertRaises(RuntimeError):
            w.tick(worker, lambda: True)
        w.tick(worker, lambda: True)

        def invalid(cwd, prompt, writable):
            (cwd / "test_main.py").write_text("cannot own this test")
            return worker(cwd, prompt, writable)

        w.tick(invalid, lambda: True)
        self.assertNotIn(b"cannot own", f.snapshot("double")["test_main.py"])
        self.assertEqual(crew.task_for(f.load("double")["run"], "build")["state"], "ready")

    def test_review_requires_explicit_decision_then_rejection_returns_to_writers(self):
        self.create()
        for _ in range(3):
            w.tick(worker, lambda: True)
        w.tick(lambda *_: "probably OK", lambda: True)
        self.assertEqual(crew.task_for(f.load("double")["run"], "review")["state"], "ready")
        w.tick(lambda *_: '{"decision":"reject","note":"Missing input case."}', lambda: True)
        project = f.load("double")
        self.assertIsNone(project["check"])
        self.assertIn("Missing input case", project["run"]["reason"])
        self.assertEqual(crew.task_for(project["run"], "build")["state"], "ready")


if __name__ == "__main__":
    unittest.main()
