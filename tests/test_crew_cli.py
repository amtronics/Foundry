"""One process per operation, with all state confined to a disposable factory."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
PLAN = "Double an integer and test that doubling three gives six."


class CrewCLITests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(dir=ROOT)))
        for name in ("factory.py", "crew.py", "project_tasks.py", "roles.json"):
            shutil.copyfile(ROOT / name, self.root / name)
        shutil.copytree(ROOT / "templates", self.root / "templates")
        self.command("factory.py", "new", "Demo", "--template", "python", "--brief", PLAN)
        self.app = self.root / "projects" / "demo" / "app"

    def command(self, *args, rejected=False):
        result = subprocess.run([sys.executable, "-B", *args], cwd=self.root,
                                capture_output=True, text=True, timeout=15)
        if rejected:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertTrue(result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def project(self):
        return json.loads(self.command("factory.py", "show", "demo"))

    def crew(self, action, *args, rejected=False):
        output = self.command("crew.py", action, "demo", *args, rejected=rejected)
        if not rejected:
            return json.loads(output)

    def dispatch(self, *ids):
        jobs = self.crew("dispatch")["jobs"]
        self.assertCountEqual([j["id"] for j in jobs], ids)
        for job in jobs:
            for key in ("lease", "prompt", "owner", "role"):
                self.assertTrue(job[key])
        return {j["id"]: j for j in jobs}

    def finish(self, job, note, *, rejected=False):
        self.crew("finish", job["id"], "--lease", job["lease"], "--note", note, rejected=rejected)

    def plan(self, *settings):
        self.crew("init", *settings)
        self.finish(self.dispatch("plan")["plan"], PLAN)
        self.assertEqual(self.project()["plan"], PLAN)

    def staging(self, job):
        workdir = Path(job["workdir"]).resolve()
        self.assertTrue(workdir.is_relative_to(self.root))
        self.assertNotEqual(workdir, self.app)
        return workdir

    def implement(self, *, broken=False):
        jobs = self.dispatch("build", "tests")
        build = self.staging(jobs["build"])
        tests = self.staging(jobs["tests"])
        self.assertNotEqual(build, tests)
        (build / "main.py").write_text("def double(x): return x\n" if broken
                                          else "def double(x): return x * 2\n")
        (build / "README.md").write_text("Use double(x) to multiply x by two.")
        self.finish(jobs["build"], "Implemented double and documented usage.")
        (tests / "test_main.py").write_text(
            "import unittest, main\n"
            "class Example(unittest.TestCase):\n"
            "    def test_double(self): self.assertEqual(main.double(3), 6)\n"
        )
        self.finish(jobs["tests"], "Tested doubling three.")

    def test_restart_between_every_step_and_stop_for_human_review(self):
        self.plan("--parallel", "2")
        self.implement()
        jobs = self.dispatch("review", "security")
        checked = self.project()
        self.assertEqual(checked["stage"], "verified")
        self.assertEqual(checked["check"]["count"], 1)
        self.finish(jobs["review"], "The implementation returns six for three.")
        self.assertNotEqual(self.project()["stage"], "review")
        self.finish(jobs["security"], "No external access required.")
        self.dispatch()
        project = self.project()
        self.assertEqual(project["stage"], "review")
        self.assertEqual(project["releases"], [])
        self.assertFalse(list(self.app.parent.glob("*.zip")))

    def test_competing_dispatchers_claim_distinct_jobs(self):
        self.plan("--parallel", "2")
        with ThreadPoolExecutor(max_workers=2) as pool:
            calls = [pool.submit(self.crew, "dispatch", "--limit", "1") for _ in range(2)]
            batches = [call.result()["jobs"] for call in calls]
        self.assertEqual([len(batch) for batch in batches], [1, 1])
        jobs = [batch[0] for batch in batches]
        self.assertCountEqual([j["id"] for j in jobs], ["build", "tests"])
        self.assertNotEqual(jobs[0]["lease"], jobs[1]["lease"])
        claimed = [t["id"] for t in self.crew("status")["tasks"] if t["state"] == "claimed"]
        self.assertCountEqual(claimed, ["build", "tests"])

    def test_wrong_role_edit_is_rejected_without_changing_app(self):
        self.plan()
        tests = self.dispatch("build", "tests")["tests"]
        original = (self.app / "main.py").read_bytes()
        workdir = self.staging(tests)
        (workdir / "main.py").write_text("print('Wrong role')\n")
        self.finish(tests, "Edited implementation as tester", rejected=True)
        self.assertEqual((self.app / "main.py").read_bytes(), original)

    def test_paused_lease_cannot_complete_new_attempt(self):
        self.crew("init")
        old = self.dispatch("plan")["plan"]
        self.crew("pause")
        self.finish(old, "Late reply", rejected=True)
        self.crew("resume")
        new = self.dispatch("plan")["plan"]
        self.assertNotEqual(new["lease"], old["lease"])
        self.finish(old, "Stale reply", rejected=True)
        self.finish(new, PLAN)
        self.assertEqual(self.project()["plan"], PLAN)
        self.finish(new, "Replay", rejected=True)

    def test_failed_checks_reopen_implementation_before_review(self):
        self.plan("--no-security", "--attempts", "3")
        self.implement(broken=True)
        failed = self.crew("dispatch")
        self.assertEqual(failed["jobs"], [])
        self.assertEqual(failed["state"], "active")
        self.assertTrue(failed["reason"])
        self.assertIn("AssertionError", self.project()["check"]["log"])
        self.implement()
        review = self.dispatch("review")["review"]
        self.finish(review, "Confirmed corrected behavior.")
        self.dispatch()
        self.assertEqual(self.project()["stage"], "review")

    def test_transient_failure_reissues_lease(self):
        self.crew("init", "--attempts", "2")
        first = self.dispatch("plan")["plan"]
        self.crew("fail", "plan", "--lease", first["lease"], "--note", "Interrupted")
        second = self.dispatch("plan")["plan"]
        self.assertNotEqual(first["lease"], second["lease"])
        self.finish(first, "Stale reply", rejected=True)
        self.finish(second, PLAN)
        tasks = {t["id"]: t for t in self.crew("status")["tasks"]}
        self.assertEqual(tasks["plan"]["attempts"], 2)
        self.assertEqual(tasks["plan"]["state"], "done")

    def test_attempt_exhaustion_requires_explicit_retry(self):
        self.crew("init", "--attempts", "1")
        first = self.dispatch("plan")["plan"]
        self.crew("fail", "plan", "--lease", first["lease"], "--note", "Interrupted")
        self.assertEqual(self.crew("status")["state"], "blocked")
        self.crew("retry", "--attempts", "2")
        second = self.dispatch("plan")["plan"]
        self.assertNotEqual(second["lease"], first["lease"])
        self.finish(second, PLAN)
        self.assertEqual(self.project()["plan"], PLAN)
