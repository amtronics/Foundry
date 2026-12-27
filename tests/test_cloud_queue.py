from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_queue as q
import crew
import factory as f
from tests.test_factory import SAMPLES


class QueueTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory(dir=f.ROOT))
        self.enterContext(patch.object(f, "PROJECTS", Path(root) / "projects"))
        f.PROJECTS.mkdir()

    def new(self, key):
        return f.create(key, "python", "Example project")

    def test_queue_action_and_resume(self):
        self.assertEqual(q.begin()["action"], "idle")
        self.new("demo")
        job = q.begin()
        self.assertEqual(job["project"], "demo")
        self.assertEqual(q.begin()["action"], "busy")
        with self.assertRaises(f.Problem):
            q.close("demo", job["run"], "old")
        q.close("demo", job["run"], job["start"])
        self.assertEqual(len(q.read()["recent"]), 1)
        self.assertEqual(q.begin()["run"], job["run"])

    def test_paused_claimed_review_blocked_and_released_skipped(self):
        crew.control(crew.control(self.new("hold"), "init"), "pause")
        crew.control(self.new("other"), "init")
        crew.dispatch("other")
        for key in ("review", "released"):
            self.new(key)
            f.start(key, "Double a number")
            for name, data in {**SAMPLES["python"], "README.md": "Example"}.items():
                (f.folder(key) / "app" / name).write_text(data)
            f.verify(key)
            p = f.submit(key, "Ready")
            if key == "released":
                f.approve(key, f.status(p)["version"])
        p = crew.control(self.new("spent"), "init", {"attempts": 1})
        j = crew.dispatch(p["id"])["jobs"][0]
        crew.handoff(f.load("spent"), "fail", "plan", j["lease"], "Stopped")
        self.assertEqual(q.begin()["action"], "idle")

    def test_crash_recovery_and_stale_close(self):
        self.new("one")
        first = q.begin()
        with patch.object(q, "now", return_value=q.now()+timedelta(hours=1)):
            next_job = q.begin()
            self.assertEqual(next_job["run"], first["run"])
            with self.assertRaises(f.Problem):
                q.close("one", first["run"], first["start"])
            f.revise("one", "Feedback")
            entry = q.close("one", next_job["run"], next_job["start"])
            self.assertEqual(entry["outcome"], "superseded")
