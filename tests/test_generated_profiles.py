"""Registration, profile storage and completion gates on disposable fixtures."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

import check_profiles as cp
import factory as f
import repo_checks
import repository
import voiceos
from tests.test_check_profiles import package, plan, SHA


class GeneratedProfiles(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/"roles.json").write_bytes((f.ROOT/"roles.json").read_bytes())
        self.enterContext(patch.object(f,"ROOT",root))
        self.enterContext(patch.object(f,"PROJECTS",root/"projects"))

    def test_auto_registers_paused_on_a_real_local_git_worktree(self):
        root=f.folder("sample")/"sample"
        root.mkdir(parents=True)
        tree=root.parent/"sample-worktrees"/"check"
        def git(*args):
            subprocess.run(["git","-C",str(root),"-c","user.name=Test","-c","user.email=test@example.com",
                            *args],check=True,capture_output=True)
        git("init","--template=","-b","main")
        git("remote","add","origin","https://github.com/example/sample.git")
        (root/"package.json").write_bytes(package())
        git("add","package.json")
        git("commit","-m","initial")
        git("update-ref","refs/remotes/origin/main","HEAD")
        git("worktree","add","-qb","codex/check",str(tree))
        # Use the dashboard's command without an explicit profile, on a local fixture.
        argv = ["repository.py", "add", "Sample", "--id", "sample", "--repo", "example/sample",
                "--mode", "maintain", "--hold", "--brief=Fix a bug", "--existing", "check"]
        with patch("sys.argv", argv), patch("builtins.print"):
            repository.main()
        p=f.load("sample")
        self.assertEqual(p["run"]["state"],"paused")
        cfg=f.status(p)["repository"]
        self.assertEqual(cfg["profile"],"node")
        self.assertEqual(cfg["check_profile"]["required"],["node24","node-test"])
        self.assertEqual(cfg["check_profile"]["revision"],cfg["commit"])
        self.assertFalse(repo_checks.validate(p,repository.snapshot(p))[0])
        with self.assertRaisesRegex(f.Problem,"inputs changed"):
            repo_checks.validate(p,{"package.json":package(version="2")})

    def test_auto_node_executes_fixed_checks_and_ignores_unreviewed_steps(self):
        files={"package.json":package(scripts={"test":"node --test","lint":"eslint .",
               "typecheck":"tsc --noEmit","build":"tsc -p tsconfig.build.json","prepare":"DO_NOT_RUN"},
               devDependencies={"typescript":"5","eslint":"10"},packageManager="pnpm@"+cp.PNPM),
               "tsconfig.build.json":b"{}","pnpm-lock.yaml":b"lock"}
        profile=cp.public_plan(cp.require_ready(cp.analyse("app/repo",SHA,files)))
        p={"repository":dict(slug="app/repo",commit=SHA,profile="node",check_profile=profile)}
        f.PROJECTS.mkdir()
        (f.ROOT/"pnpm-cache").mkdir()
        (f.ROOT/"pnpm-cache/lockfile-verified.jsonl").write_text("{}")
        with patch.object(repo_checks,"TOOLS",f.ROOT), patch.object(repo_checks,"_run",
                side_effect=[b"v24.0",b"",b"",b"",b"3\n",b""]) as run:
            result=repo_checks.check(p,files)
        self.assertEqual(result["count"],3)
        self.assertEqual([step["name"] for step in result["steps"]],
                         ["Node.js 24","Frozen offline install","typecheck","lint","node --test","build"])
        self.assertNotIn("DO_NOT_RUN",repr(run.call_args_list))
        p["repository"]["check_profile"]["required"].remove("lint")
        with self.assertRaises(f.Problem):
            repo_checks.validate(p,files)

    def test_workflow_changes_regenerate_fingerprint(self):
        pkg=package()
        base=cp.analyse("test/pkg",SHA,{"package.json":pkg})
        extra=cp.analyse("test/pkg",SHA,{"package.json":pkg,".github/workflows/test.yml":
                         b"  - run: pnpm lint\n  - run: pnpm test:ci\n  - run: pnpm build && other"})
        self.assertEqual(extra["ci"],["integration","lint"])
        self.assertNotEqual(base["fingerprint"],extra["fingerprint"])
        self.assertEqual(base["required"],extra["required"])

    def test_heartbeat_persists_only_the_expected_revision_and_rejects_tampering(self):
        summary=cp.worker_summary(plan())
        voiceos.worker(dict(action="heartbeat",revision=SHA))
        self.assertTrue(voiceos.worker(dict(action="peek"))["needs_profile"])
        for bad in ({"required":[]},{"revision":"a"*40},{"ci":["remote command"]}):
            with self.assertRaises(f.Problem):
                voiceos.worker(dict(action="heartbeat",revision=SHA,profile=summary|bad))
        voiceos.worker(dict(action="heartbeat",revision=SHA,profile=summary))
        self.assertNotIn("needs_profile",voiceos.worker(dict(action="peek")))
        stored=voiceos.workspace()["profile"]
        self.assertEqual(stored["required"],list(cp.WINDOWS_STEPS))
        self.assertIn("PostgreSQL 18",stored["detected"])
        voiceos.worker(dict(action="heartbeat",revision="b"*40))
        self.assertIsNone(voiceos.workspace()["profile"])

    def test_missing_required_check_rejected_even_if_all_reported_steps_pass(self):
        key=voiceos.create(dict(title="Profile test",brief="Verify only",mode="verify",
                                request_id=str(uuid.uuid4())))["id"]
        job=voiceos.worker(dict(action="claim",revision=SHA,profile=cp.worker_summary(plan())))
        self.assertEqual(job["task"]["profile"]["revision"],SHA)
        self.assertNotIn(job["lease"],json.dumps(voiceos.workspace()))
        finish=dict(action="finish",id=key,lease=job["lease"],status="passed",
                    branch="codex/foundry-profile-test",revision=SHA,
                    agents=[dict(name=n,status="passed") for n in ("QA","Code reviewer")])
        checks=[dict(name=cp.LABELS[k],status="passed") for k in cp.WINDOWS_STEPS]
        with self.assertRaisesRegex(f.Problem,"Missing required"):
            voiceos.worker(dict(finish,checks=checks[:-1]))
        self.assertEqual(voiceos.worker(dict(finish,checks=checks))["status"],"passed")
