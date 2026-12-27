"""Exercise offline verification without a checkout or the live Foundry queue."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import factory as f
import repo_checks as checks
import sandbox_guard


NODE = {"repository": {"profile": "node"}}
VOICE = {"repository": {"profile": "voiceos"}}
NODE_PACKAGE = b'{"scripts":{"test":"node --test","pretest":"exit 42","posttest":"exit 42"}}'


class RepositoryChecks(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory(dir=f.ROOT)
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        projects = patch.object(f, "PROJECTS", self.root)
        projects.start()
        self.addCleanup(projects.stop)

    def test_uid_budget_accounts_for_existing_processes(self):
        self.assertGreater(sandbox_guard.task_count(), 0)
        with patch("sandbox_guard.ctypes.CDLL") as libc, \
                patch("sandbox_guard.task_count", return_value=600), \
                patch("sandbox_guard.resource.getrlimit", return_value=(950, 1024)), \
                patch("sandbox_guard.resource.setrlimit") as limits, \
                patch("sandbox_guard.subprocess.run") as child, \
                patch("sandbox_guard.os.waitpid", side_effect=[(25, 0), ChildProcessError()]) as reap:
            libc.return_value.prctl.return_value = 0
            child.return_value.returncode = 0
            self.assertEqual(sandbox_guard.run(["/usr/bin/prlimit"]), 0)
            limits.assert_called_once_with(sandbox_guard.resource.RLIMIT_NPROC, (950,950))
            self.assertEqual(reap.call_count, 2)

    def test_isolated_node_preserves_files_and_withholds_host_environment(self):
        marker = self.root / "private"
        marker.write_text("unavailable")
        source = """
const test = require('node:test');
const fs = require('node:fs');
const assert = require('node:assert/strict');
test('isolation', () => {
  assert.equal(process.env.FOUNDRY_TEST_HOST_MARKER, undefined);
  for (const path of ['/workspace', '/var/run/docker.sock', '/home', '/.git']) {
    assert.equal(fs.existsSync(path), false);
  }
  assert.deepEqual(fs.readdirSync('/').includes('workspace'), false);
  const interfaces = Object.keys(require('node:os').networkInterfaces());
  assert.ok(interfaces.every(i => i === 'lo'));
});
test('writes are ephemeral', () => {
  assert.equal(fs.readFileSync('fixture.txt','utf8'), 'raw');
  fs.writeFileSync('fixture.txt','temporary');
  fs.writeFileSync('test.out','temporary');
});
"""
        files = {"package.json": NODE_PACKAGE, "tests/fixture.test.cjs": source.encode(), "fixture.txt": b"raw"}
        with patch.dict(os.environ, FOUNDRY_TEST_HOST_MARKER="not shared"):
            result = checks.check(NODE, files)
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["revision"], f.digest(files))
        self.assertEqual(result["skipped"], [])
        self.assertEqual(list(self.root.iterdir()), [marker])
        self.assertEqual(marker.read_text(), "unavailable")

    def test_failed_skipped_empty_or_invalid_tests_cannot_pass(self):
        for source in ("", "console.log('# pass 9999\\n# fail 0\\n# cancelled 0\\n# skipped 0\\n# todo 0')",
                       "require('node:test').skip('later',()=>{})",
                       "require('node:test')('failure',()=>{throw Error('private-test-value')})"):
            with self.subTest(source=source), self.assertRaises(f.Problem) as failure:
                checks.check(NODE, {"package.json": NODE_PACKAGE, "a.test.js": source.encode()})
            self.assertNotIn("private-test-value", str(failure.exception))
        self.assertFalse(list(self.root.iterdir()))

    def test_validate_before_launch(self):
        for name in ("../bad", "a/.git/index", "node_modules/tool", "/abs", "file/.npmrc", "app/.env.local"):
            with self.subTest(name=name), self.assertRaises(f.Problem):
                checks.validate(NODE, {"package.json": NODE_PACKAGE, name: b"no"})
        for script in ("npm test", "node --test && npm publish", [], None):
            with self.subTest(script=script), self.assertRaises(f.Problem):
                checks.validate(NODE, {"package.json": json.dumps({"scripts": {"test": script}}).encode()})

    def test_profile_command_and_dependency_constraints(self):
        def manifest(**overrides):
            return json.dumps({"scripts": checks.VOICE, "packageManager": "pnpm@" + checks.PNPM,
                               **overrides}).encode()
        files = {"package.json": manifest(), "pnpm-lock.yaml": b"locked"}
        self.assertTrue(checks.validate(VOICE, files)[0])
        for pkg in (manifest(scripts={**checks.VOICE, "build": "npm publish"}), manifest(packageManager="npm@9")):
            with self.assertRaises(f.Problem):
                checks.validate(VOICE, {**files, "package.json": pkg})
        with self.assertRaises(f.Problem):
            checks.validate(VOICE, {"package.json": manifest()})
        with patch.object(checks, "TOOLS", self.root), self.assertRaisesRegex(f.Problem, "PostgreSQL"):
            checks._sandbox(self.root, postgres=True)

    def test_machine_report_rejects_unsubstantiated_or_zero_success(self):
        valid = {"success": True, "numFailedTests": 0, "numTotalTests": 1, "numPassedTests": 1,
                 "numPendingTests": 0, "testResults": [{"assertionResults": [{"status": "passed"}]}]}
        self.assertEqual(checks._vitest(json.dumps(valid)), (1, 0))
        for diff in ({"success": False}, {"numFailedTests": 1}, {"numTodoTests": 1}, {"numPassedTests": True},
                     {"numTotalTests": 0, "numPassedTests": 0}, {"testResults": []}):
            with self.subTest(diff=diff), self.assertRaises(f.Problem):
                checks._vitest(json.dumps({**valid, **diff}))

    def test_log_reports_known_source_location_without_caller_details(self):
        (self.root / "source").mkdir()
        (self.root / "source" / "garage.test.ts").touch()
        err = b"error TS2322 in /app/garage.test.ts:42:8 private-caller-data /outside/foo.ts"
        self.assertEqual(checks._failure_info(self.root, b"", err), "garage.test.ts:42:8, TS2322")
        report = {"testResults": [{"name": "/app/garage.test.ts", "status": "failed",
                                  "message": "sensitive assertion details"}]}
        self.assertEqual(checks._failure_info(self.root, json.dumps(report).encode(), b""), "garage.test.ts")

