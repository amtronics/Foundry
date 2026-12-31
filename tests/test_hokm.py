"""Coverage for automatic Hokm registration and the isolated worker boundary."""
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

import check_profiles as cp
import factory as f
import hokm_runner as runner
import prepare_checks
import repo_checks


class HokmChecks(unittest.TestCase):
    def setUp(self):
        self.files = {p:b"" for p in ["server/index.ts", "tsconfig.json", "vite.config.ts",
                                      "deploy/test-deploy.sh", "deploy/deploy.sh"]}
        package = dict(scripts={"test":"vitest run", "typecheck":"tsc --noEmit", "build":"CUSTOM"},
                       devDependencies={"vitest":"3", "typescript":"5", "vite":"7", "@playwright/test":"1"},
                       packageManager="pnpm@10.32.1")
        self.files["package.json"]=json.dumps(package).encode()
        self.files["pnpm-lock.yaml"]=b"fixture"
        self.files[".github/workflows/check.yml"]=b" - run: pnpm test\n - run: pnpm build\n - run: sh deploy/test-deploy.sh\n"
        pins={k:sha256(self.files[k]).hexdigest() for k in cp.HOKM_INPUTS}
        self.enterContext(patch.object(cp, "HOKM_INPUTS", pins))
        self.sha="a"*40
        plan=cp.public_plan(cp.require_ready(cp.analyse(cp.HOKM_SLUG,self.sha,self.files)))
        self.project={"repository":dict(slug=cp.HOKM_SLUG, commit=self.sha, profile="node", check_profile=plan)}

    def test_detection_is_scoped_and_immutable(self):
        plan=self.project["repository"]["check_profile"]
        self.assertEqual(plan["runner"],"vps")
        self.assertEqual(plan["required"],["node24","install","typecheck","vitest","rollback","build"])
        self.assertEqual(plan["ci"],["build","rollback","vitest"])
        self.assertIn("Playwright",plan["detected"])
        self.assertTrue(repo_checks.validate(self.project,self.files)[0])
        self.assertTrue(cp.analyse("other/Hokm",self.sha,self.files)["blockers"])
        for key in ("package.json","pnpm-lock.yaml","pnpm-workspace.yaml",".github/workflows/check.yml"):
            with self.subTest(key=key), self.assertRaises(f.Problem):
                repo_checks.validate(self.project,self.files|{key:self.files.get(key,b"")+b" "})
        plan["required"].remove("vitest")
        with self.assertRaises(f.Problem):
            repo_checks.validate(self.project,self.files)

    def test_invalid_source_cannot_be_sent_to_a_worker(self):
        with self.assertRaisesRegex(f.Problem,"shared cache"):
            prepare_checks.approved_files(self.project, "test")
        for name in ("../env","/file","a/../../root",".git/config","node_modules/x","app\\test"):
            with self.assertRaises(ValueError):
                runner.archive({name:b"data"})
        for key in ("deploy/deploy.sh","deploy/test-deploy.sh","server/index.ts"):
            with self.assertRaises(f.Problem):
                repo_checks.validate(self.project,{n:data for n,data in self.files.items() if n!=key})

    def test_each_step_is_fixed_and_has_no_network_or_mounts(self):
        with patch.object(runner.subprocess,"run") as invoke:
            invoke.return_value.returncode=0
            for key in runner.COMMANDS:
                runner.run_step(key,b"data")
                args=invoke.call_args.args[0]
                self.assertIn("--network=none",args)
                self.assertIn("--read-only",args)
                self.assertIn("--cap-drop=ALL",args)
                self.assertIn("--user=1000:1000",args)
                self.assertNotIn("--mount",args)
                self.assertNotIn("-v",args)
                self.assertNotIn("CUSTOM",args[-1])
                self.assertIn("--frozen-lockfile --offline --ignore-scripts",args[-1])
            invoke.return_value.returncode=1
            with self.assertRaises(ValueError):
                runner.run_step("build",b"data")

    def test_only_complete_evidence_is_accepted(self):
        report=dict(success=True,numFailedTests=0,numTotalTests=1,numPassedTests=1,numPendingTests=0,
                    testResults=[{"assertionResults":[{"status":"passed"}]}])
        with patch("hokm_runner.shutil.which",return_value="docker"), patch("hokm_runner.run_step") as step:
            step.return_value=json.dumps(report)
            result=repo_checks.check(self.project,self.files)
            self.assertEqual([call.args[0] for call in step.call_args_list],list(runner.COMMANDS))
            self.assertEqual(result["revision"],f.digest(self.files))
            self.assertEqual(result["count"],1)
            self.assertEqual(cp.missing_steps(self.project["repository"]["check_profile"],result["steps"]),[])
            for bad in ({"success":False},{"numFailedTests":1},{"numTotalTests":0},{"testResults":[]}):
                step.return_value=json.dumps(report|bad)
                with self.assertRaises(f.Problem):
                    repo_checks.check(self.project,self.files)
            report.update(numPendingTests=1,numTotalTests=2)
            report["testResults"][0]["assertionResults"].append({"status":"pending"})
            step.return_value=json.dumps(report)
            with self.assertRaisesRegex(f.Problem,"without skips"):
                repo_checks.check(self.project,self.files)
