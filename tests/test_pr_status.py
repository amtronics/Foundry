"""Exercise PR observations on disposable Git repositories with a mocked GitHub transport."""
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import cloud_audit
import cloud_queue
import factory as f
import pr_status
import server
from tests import test_github_review


class PRStatusTests(TestCase):
    def setUp(self):
        # Start from a real reviewed local Git tree and the publisher's recorded draft.
        fixture = test_github_review.GithubReviewTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.prepare()
        self.ticket = fixture.sync()
        self.source = fixture.source
        self.remote = fixture.pr()
        self.api = fixture.github
        self.api.reset_mock()
        self.api.side_effect = None
        self.api.return_value = self.remote
        self.project = f.load("example")
        self.enterContext(patch.object(cloud_queue, "logpath", return_value=f.PROJECTS / ".queue-test.json"))

    def merge(self):
        self.remote.update(state="closed", draft=False, merged=True, merged_at="2026-05-20T14:49:00Z",
                           merge_commit_sha="f" * 40)
        self.remote["base"]["sha"] = "e" * 40  # Merging naturally moves main.

    def get(self):
        return f.load("example")

    def check(self):
        result, = pr_status.sweep("example", force=True)
        self.assertFalse(result["error"])
        return self.get()

    def begin(self, *arguments):
        with patch("sys.argv", ["cloud_queue.py", "begin", *arguments]), \
                patch("sys.stdout", new_callable=StringIO) as stdout:
            cloud_queue.main()
        return json.loads(stdout.getvalue())

    def test_scheduled_check_observes_merge_and_preserves_original_audit(self):
        before = f.status(self.get())
        run_id = before["run"]["id"]
        receipt = dict(start=cloud_queue.now().isoformat(), **cloud_queue.receipt(before, "checked"))
        cloud_queue.write(dict(current=None, recent=[receipt]))
        self.merge()
        with patch("repository.check") as check:
            self.assertEqual(self.begin()["action"], "idle")
            self.assertEqual(self.get()["stage"], "completed")
            current, saved = cloud_audit.reviewed("example", run_id)
            self.assertEqual(current["revision"], before["revision"])
            self.assertEqual(saved, receipt)
            self.assertEqual(cloud_queue.read()["recent"], [receipt])
            check.assert_not_called()
        self.api.assert_called_once_with("example/widget", "pulls/12", timeout=pr_status.TIMEOUT)
        self.assertLessEqual(pr_status.TIMEOUT, 10)
        cloud_queue.write(dict(current=None, recent=[dict(receipt, tests=0)]))
        with self.assertRaises(f.Problem):
            cloud_audit.reviewed("example", run_id)

    def test_targeted_scheduled_check_only_observes_selected_project(self):
        self.merge()
        other = f.create("Other", "python", "Local only")
        with patch.object(pr_status, "sweep", wraps=pr_status.sweep) as sweep:
            self.assertEqual(self.begin("--project", "example")["action"], "idle")
            sweep.assert_called_once_with("example")
        self.assertEqual(self.get()["stage"], "completed")
        self.assertEqual(f.load("other"), other)
        self.api.assert_called_once()

    def test_scheduled_check_continues_after_timeout(self):
        self.api.side_effect = f.Problem("Timeout")
        f.create("Other", "python", "Local only")
        result = self.begin()
        self.assertEqual(result["action"], "coordinate")
        self.assertEqual(result["project"], "other")
        self.assertEqual(self.get(), self.project)
        self.assertTrue(pr_status.observation(self.get())["error"])

    def test_automatic_sweep_stops_starting_requests_after_its_deadline(self):
        with patch("pr_status.time.monotonic", side_effect=[0, 16]):
            self.assertEqual(pr_status.sweep(), [])
        self.api.assert_not_called()

    def test_dashboard_background_check_and_queue_share_cooldown(self):
        self.remote["draft"] = False
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.return_value = True
        server.observe_reviews(stop)
        self.assertFalse(self.get()["pull_request"]["draft"])
        self.assertEqual(self.begin()["action"], "idle")
        self.api.assert_called_once()
        status = f.status(self.get())
        self.assertIn("checked_at", status["pr_status"])
        self.assertEqual(status["pr_status"]["error"], "")

    def test_preview_failure_does_not_starve_scheduled_checks(self):
        self.api.side_effect = f.Problem("Unavailable in preview")
        self.assertTrue(pr_status.sweep(background=True)[0]["error"])
        self.assertEqual(pr_status.sweep(background=True), [])
        self.api.side_effect = None
        self.merge()
        self.assertEqual(self.begin()["action"], "idle")
        self.assertEqual(self.get()["stage"], "completed")
        self.assertEqual(self.api.call_count, 2)

    def test_unchanged_status_does_not_invalidate_dashboard_version(self):
        before = f.status(self.project)
        after = f.status(self.check())
        self.assertEqual(after["version"], before["version"])
        self.assertNotEqual(after["pr_status"], before["pr_status"])
        self.assertEqual(after["events"], before["events"])

    def test_matching_merge_is_terminal_and_idempotent(self):
        self.merge()
        project = self.check()
        self.api.assert_called_once_with("example/widget", "pulls/12", timeout=pr_status.TIMEOUT)
        self.assertEqual(project["stage"], "completed")
        with self.assertRaises(f.Problem):
            f.revise("example", "Do not reopen an already merged branch")
        self.assertEqual(project["run"]["state"], "completed")
        for field in ("check", "feedback", "review", "repository", "releases"):
            self.assertEqual(self.project[field], project[field])
        self.assertEqual(self.project["run"]["tasks"], project["run"]["tasks"])
        ticket = project["pull_request"]
        self.assertEqual(ticket["state"], "merged")
        self.assertEqual(ticket["head"], self.ticket["head"])
        self.assertEqual(ticket["merged_at"], self.remote["merged_at"])
        self.assertEqual(ticket["merge_commit_sha"], self.remote["merge_commit_sha"])
        self.assertEqual(len(project["events"]), len(self.project["events"]) + 1)
        self.assertEqual(pr_status.sweep(force=True), [])
        self.assertEqual(self.get(), project)
        self.api.assert_called_once()

    def test_draft_ready_closed_and_reopened(self):
        self.assertEqual(self.check(), self.project)
        self.remote.update(draft=False)
        ready = self.check()
        self.assertEqual(ready["pull_request"]["state"], "open")
        self.assertFalse(ready["pull_request"]["draft"])
        self.assertEqual(self.check(), ready)
        self.remote.update(state="closed", closed_at="2026-05-19T10:30:00Z")
        closed = self.check()
        self.assertEqual(closed["stage"], "review")
        self.assertEqual(closed["run"]["state"], "review")
        self.assertEqual(closed["pull_request"]["state"], "closed")
        self.assertEqual(closed["pull_request"]["closed_at"], self.remote["closed_at"])
        self.remote.update(state="open", draft=True, closed_at=None)
        self.assertEqual(self.check()["pull_request"], self.ticket)

    def test_merged_different_head_does_not_complete_this_change(self):
        self.merge()
        self.remote["head"]["sha"] = "a" * 40
        project = self.check()
        ticket = project["pull_request"]
        self.assertEqual(project["stage"], "review")
        self.assertEqual(ticket["state"], "diverged")
        self.assertEqual(ticket["remote_state"], "merged")
        self.assertEqual(ticket["remote_head"], "a" * 40)
        self.assertEqual(ticket["head"], self.ticket["head"])
        self.assertNotIn("merged_at", ticket)
        self.remote["head"]["sha"] = self.ticket["head"]
        self.assertEqual(self.check()["stage"], "completed")

    def test_untrusted_or_inconsistent_responses_are_not_applied(self):
        self.merge()
        for obj, field, value in (
            (self.remote, "number", 42),
            (self.remote, "html_url", "https://wrong.invalid/"),
            (self.remote["head"]["repo"], "full_name", "another/widget"),
            (self.remote["base"]["repo"], "full_name", "another/widget"),
            (self.remote["head"], "ref", "codex/wrong"),
            (self.remote["base"], "ref", "other"),
            (self.remote, "merged", "false"),
            (self.remote, "merged", False),
            (self.remote, "state", "open"),
            (self.remote, "merged_at", None),
            (self.remote, "merge_commit_sha", "not-a-sha"),
        ):
            with self.subTest(field=field), patch.dict(obj, {field: value}):
                self.assertTrue(pr_status.sweep(force=True)[0]["error"])
                self.assertEqual(self.get(), self.project)

    def test_outage_recovery_cooldown_and_private_errors(self):
        self.api.side_effect = f.Problem("Private upstream details")
        result, = pr_status.sweep()
        self.assertTrue(result["error"])
        self.assertEqual(self.get(), self.project)
        observed = pr_status.observation(self.project)
        self.assertIn("checked_at", observed)
        self.assertNotIn("Private upstream details", json.dumps(observed))
        self.assertEqual(observed["error"], result["error"])
        self.assertEqual(pr_status.sweep(), [])
        self.api.assert_called_once()
        self.api.side_effect = None
        with patch("pr_status.time.time", return_value=pr_status.time.time() + pr_status.COOLDOWN + 1):
            self.assertEqual(pr_status.sweep()[0]["error"], "")
        self.assertFalse(pr_status.observation(self.get())["error"])
        self.assertEqual(self.get(), self.project)

    def test_stale_work_and_unsafe_links_never_call_github(self):
        for field, value in (("revision", "b" * 64), ("number", "12?other"), ("run", "old"),
                             ("branch", "codex/different"), ("url", "https://wrong.invalid/")):
            with self.subTest(field=field):
                project = self.get()
                project["pull_request"] = dict(self.ticket, **{field: value})
                f.record(project, "review", "Mismatched local link")
                self.assertTrue(pr_status.sweep(force=True)[0]["error"])
        f.record(self.project, "review", "Restored fixture")
        self.source.write_text("changed locally\n")
        self.assertTrue(pr_status.sweep(force=True)[0]["error"])
        self.api.assert_not_called()

    def test_request_does_not_hold_lock_or_overwrite_a_new_run(self):
        self.merge()

        def during_request(*args, **kwargs):
            with f.locked():
                f.revise("example", "One more change")
            return self.remote

        self.api.side_effect = during_request
        self.assertEqual(pr_status.sweep(), [])
        self.assertEqual(self.get()["stage"], "queued")
        self.assertEqual(self.get()["pull_request"], self.ticket)

    def test_old_observation_cannot_override_newer_poll(self):
        self.merge()

        def during_request(*args, **kwargs):
            self.api.side_effect = None
            self.api.return_value = dict(self.remote, merged=False, merged_at=None, state="open")
            self.check()
            return self.remote

        self.api.side_effect = during_request
        self.assertEqual(pr_status.sweep(), [])
        self.assertEqual(self.get()["stage"], "review")
        self.assertFalse(self.get()["pull_request"]["draft"])

    def test_local_projects_and_unlinked_or_unready_reviews_are_skipped(self):
        f.create("Another", "python", "Local only")
        project = self.get()
        for state in ("pending", "blocked", "empty"):
            project["pull_request"]["state"] = state
            f.record(project, "review", "Not yet delivered")
            self.assertEqual(pr_status.sweep(), [])
        del project["pull_request"]
        f.record(project, "review", "Legacy")
        self.assertEqual(pr_status.sweep(), [])
        self.api.assert_not_called()
