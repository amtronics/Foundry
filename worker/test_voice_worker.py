"""Tests with the real Foundry SQLite queue and isolated local doubles."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase, mock
import uuid

if sys.platform == "win32":
    # factory imports a POSIX file lock only used by non-VoiceOS queues.
    sys.modules.setdefault("fcntl", mock.MagicMock())

import voiceos as queue
import voice_worker as w
from tests.test_check_profiles import voice

BASE = "a" * 40
HEAD = "b" * 40
URL = "https://github.com/amtronics/VoiceOS/pull/44"


class VoiceWorkerTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.enterContext(mock.patch.object(queue.f, "ROOT", root))
        self.enterContext(mock.patch.dict(os.environ, FOUNDRY_STATE=str(root / "private")))
        self.src = root / "src"
        self.src.mkdir()
        (self.src / "tests").mkdir()
        for name, data in voice().items():
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            (self.src / name).write_bytes(data)
        self.backend = mock.Mock()
        self.backend.ready.return_value = True
        self.backend.head.return_value = BASE
        self.backend.checkout.return_value = self.src
        self.backend.commit.return_value = HEAD
        steps = [dict(name=w.profiles.LABELS[k], status="passed") for k in w.profiles.WINDOWS_STEPS]
        self.backend.verify.return_value = (True, "501 passed, 0 skipped.", steps)
        self.backend.diff.return_value = "+ change"
        self.backend.publish.return_value = URL
        self.assignments = []
        self.available = True

    def create(self, mode="verify"):
        return queue.create(dict(mode=mode, title="Local tests", brief="Inspect files",
                                 request_id=str(uuid.uuid4())))["id"]

    def task(self):
        return queue.workspace()["tasks"][0]

    def ask(self, root, prompt, writable):
        self.assertEqual(root, self.src)
        self.assertNotIn(w._load()["lease"], prompt)
        role = prompt.split("Role: ")[1].split(". ")[0]
        self.assignments.append((role, writable))
        if role == "Developer":
            (root / "code.ts").write_text("test")
        if role == "Test author":
            (root / "tests" / "unit.ts").write_text("test")
        if "reviewer" in role and self.task()["mode"] != "verify":
            self.assertIn(HEAD, prompt)
            self.assertIn("+ change", prompt)
        return json.dumps(dict(status="passed", summary="Checked the fixtures"))

    def step(self, ask=None):
        return w.tick(ask or self.ask, lambda: self.available, self.backend)

    def drain(self):
        for _ in range(32):
            if not self.step():
                return
        self.fail("Worker failed to stop")

    def test_idle_and_preflight(self):
        self.assertFalse(self.step())
        self.create()
        self.available = False
        self.assertFalse(self.step())
        self.available = True
        self.backend.ready.return_value = False
        self.assertFalse(self.step())
        self.backend.head.assert_not_called()
        self.assertEqual(self.task()["status"], "queued")
        self.assertFalse(w._path().exists())

    def test_no_competing_claim(self):
        self.create()
        self.create()
        queue.worker({"action": "claim", "revision": BASE})
        self.assertFalse(w.has_work())
        self.assertFalse(self.step())
        self.backend.head.assert_not_called()

    def test_verify_read_only(self):
        key = self.create()
        self.drain()
        self.assertEqual(self.assignments, [(name, False) for name in
                         ["Architect", "QA", "Code reviewer", "Security reviewer"]])
        self.backend.commit.assert_not_called()
        self.backend.publish.assert_not_called()
        self.backend.verify.assert_called_once_with(key, BASE)
        self.assertEqual(self.task()["status"], "passed")
        self.assertFalse(w._path().exists())

    def test_pause_longer_than_lease_then_resume(self):
        key = self.create("extend")
        with mock.patch.object(queue.time, "time", return_value=1000) as clock:
            self.step()
            self.step()
            def stopped(root, _prompt, writable):
                self.assertTrue(writable)
                (root / "code.ts").write_text("partial")
                raise RuntimeError("usage limit")
            with self.assertRaises(RuntimeError):
                self.step(stopped)
            self.assertEqual(self.task()["phase"], "Paused")
            self.available = False
            self.assertFalse(self.step())
            for _ in range(30):
                clock.return_value += 600
                self.assertTrue(w.keep_alive())
            self.available = True
            self.drain()
        self.assertEqual(self.assignments.count(("Architect", False)), 1)
        self.assertEqual(self.task()["status"], "review")
        self.assertEqual(self.task()["pr_url"], URL)
        self.assertEqual(self.task()["branch"], "codex/foundry-" + key)
        self.backend.verify.assert_called_once_with(key, HEAD)
        self.backend.publish.assert_called_once_with(key, BASE, HEAD, "Local tests", mock.ANY)

    def test_expired_lease_stops_without_delivery(self):
        self.create("maintain")
        with mock.patch.object(queue.time, "time", return_value=1) as clock:
            self.step()
            clock.return_value += queue.LEASE_SECONDS + 1
            self.assertFalse(self.step())
        self.assertEqual(self.task()["status"], "blocked")
        self.assertFalse(w._path().exists())
        self.backend.publish.assert_not_called()

    def test_invalid_evidence_and_unexpected_file(self):
        self.create()
        self.step()
        self.step(lambda *_: "all good")
        self.assertEqual(self.task()["status"], "blocked")
        self.create("maintain")
        self.step()
        self.step()
        def wrong_file(root, _prompt, _writable):
            (root / "tests" / "unit.ts").write_text("test")
            return json.dumps(dict(status="passed", summary="Done"))
        self.step(wrong_file)
        self.assertEqual(self.task()["status"], "blocked")
        self.backend.commit.assert_not_called()

    def test_review_failure_invalidates_old_checks(self):
        self.create("extend")
        for _ in range(7):
            self.step()
        self.assertEqual(w._load()["steps"][0], "security")
        self.step(lambda *_: json.dumps(dict(status="failed", summary="Authorization issue")))
        self.assertEqual(w._load()["approved"], {})
        self.assertEqual(self.task()["checks"], [])
        self.drain()
        self.assertEqual(self.backend.verify.call_count, 2)
        self.assertEqual(self.assignments.count(("Code reviewer", False)), 2)
        self.backend.publish.assert_called_once()

    def test_failed_tests_stop_after_two_repairs(self):
        self.create("extend")
        self.backend.verify.return_value = (False, "1 failure", [dict(name="Suite", status="failed")])
        self.drain()
        self.assertEqual(self.task()["status"], "failed")
        self.assertEqual(self.backend.verify.call_count, 3)
        self.backend.publish.assert_not_called()

    def test_interrupted_queue_never_publishes(self):
        self.create("extend")
        for _ in range(8):
            self.step()
        self.assertEqual(w._load()["steps"], ["deliver"])
        with mock.patch.object(queue, "worker", side_effect=queue.f.Problem("offline")):
            with self.assertRaises(queue.f.Problem):
                self.step()
        self.backend.publish.assert_not_called()
        self.assertEqual(w._load()["steps"], ["deliver"])
        self.backend.head.return_value = "c" * 40
        self.step()
        self.assertEqual(self.task()["status"], "blocked")
        self.backend.publish.assert_not_called()

    def test_after_verification_tamper_fails_closed(self):
        self.create("maintain")
        for _ in range(8):
            self.step()
        (self.src / "code.ts").write_text("unreviewed")
        self.step()
        self.assertEqual(self.task()["status"], "blocked")
        self.backend.publish.assert_not_called()

    def test_missing_verification_and_bad_draft_block(self):
        self.create("maintain")
        self.backend.verify.side_effect = RuntimeError("private data")
        self.drain()
        self.assertEqual(self.task()["status"], "blocked")
        self.assertNotIn("private data", self.task()["summary"])
        self.backend.publish.assert_not_called()
        self.create("maintain")
        self.backend.verify.side_effect = None
        self.backend.publish.return_value = "https://github.com/another/project/pull/2"
        self.drain()
        self.assertEqual(self.task()["status"], "blocked")
        self.assertEqual(self.task()["pr_url"], "")
