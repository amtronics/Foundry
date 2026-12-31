"""Run on any host. Only committed objects are read. No application code is run."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import check_profiles as cp

SHA = "1"*40


def package(**kw):
    return json.dumps(dict(scripts={"test":"node --test"}) | kw).encode()


def voice():
    return {
        "package.json":package(packageManager="pnpm@"+cp.PNPM, engines={"node":">=24.0.0"},
            scripts=cp.VOICE | {"test":"vitest run","test:e2e":"vitest run --mode e2e"},
            dependencies={"pg":"8","fastify":"5","twilio":"6"},
            devDependencies={"vitest":"5","typescript":"5","eslint":"10","playwright-core":"1"}),
        "pnpm-lock.yaml":b"pinned", "pnpm-workspace.yaml":b"settings",
        ".github/workflows/verify.yaml":b"image: postgres:18-alpine\n  - run: docker build .\n  deploy:\n",
        "public/test.js":b"0", "deploy/Dockerfile.talk":b"FROM node",
        **{name:b"stub" for name in (*cp.BROWSER_TESTS,"deploy/configure-talk.py",
               "deploy/test-talk.sh","tsconfig.build.json","scripts/prompts.ts")},
    }


def plan(files=None):
    return cp.analyse(cp.VOICE_SLUG, SHA, files if files is not None else voice(), windows=True)


class AutomaticChecks(unittest.TestCase):
    def test_voiceos_first(self):
        result = cp.require_ready(plan())
        self.assertEqual(len(result["required"]),12)
        self.assertIn("PostgreSQL 18",result["detected"])
        self.assertIn("TypeScript",result["detected"])
        self.assertEqual(result["external"],["image"])
        self.assertEqual(result["workflows"],1)
        self.assertEqual(cp.validate_summary(cp.worker_summary(result),SHA)["required"],result["required"])
        self.assertNotIn("deploy",result["required"])
        factory=cp.analyse(cp.VOICE_SLUG,SHA,voice())
        self.assertIn("database",factory["required"])
        self.assertNotIn("e2e",factory["required"])
        self.assertIn("e2e",factory["external"])

    def test_changed_voiceos_never_downgrades_to_node(self):
        damaged=voice()
        del damaged["deploy/test-talk.sh"]
        for files in (damaged,voice()|{"package.json":package()},{}):
            with self.assertRaises(ValueError):
                cp.worker_summary(plan(files))
        with self.assertRaises(ValueError):
            cp.require_ready(cp.analyse(cp.VOICE_SLUG,SHA,voice(),windows=True,locks={"package.json":"0"*64}))

    def test_node_checks_come_from_fixed_commands(self):
        deps={"eslint":"10","typescript":"5","vitest":"5"}
        pkg=package(scripts={"test":"vitest run",**{k:cp.VOICE[k] for k in cp.EXTRAS}},
                    devDependencies=deps,packageManager="pnpm@"+cp.PNPM)
        out=cp.analyse("a/b",SHA,{"package.json":pkg,"pnpm-lock.yaml":b"pinned","tsconfig.build.json":b"{}"})
        self.assertEqual(cp.require_ready(out)["required"],["node24","install","typecheck","lint","vitest","build"])
        self.assertEqual(cp.analyse("org/web",SHA,{"package.json":package()})["required"],["node24","node-test"])

    def test_never_run_or_log_scripts_or_secret_values(self):
        files={"package.json":package(scripts={"test":"node --test","lint":"SECRET_COMMAND",
                                               "postinstall":"SECRET_INSTALL","deploy":"SECRET_DEPLOY"}),
               ".env": b"SECRET_VALUE", ".github/workflows/test.yml":b"run: SECRET_CI"}
        with patch("check_profiles.subprocess.run",side_effect=AssertionError):
            out=cp.require_ready(cp.analyse("app/repo",SHA,files))
        self.assertEqual(out["required"],["node24","node-test"])
        self.assertGreaterEqual(len(out["warnings"]),2)
        self.assertNotIn("SECRET",json.dumps(out))
        self.assertEqual(out,cp.analyse("app/repo",SHA,files|{".env":b"new value"}))
        self.assertNotEqual(out["fingerprint"],cp.analyse("app/repo",SHA,files|{".github/workflows/test.yml":b"changed"})["fingerprint"])

    def test_review_malformed_unsupported_conflicting_or_unpinned(self):
        for files in ({"pyproject.toml":b"pkg"}, {"package.json":b"["},{"package.json":b"[]"},
                      {"package.json":package(scripts={"test":"node --test && other"})},
                      {"package.json":package(engines={"node":"<20"})},
                      {"package.json":package(scripts={"test":"vitest run"})},
                      {"package.json":package(dependencies={"pg":"8"})},
                      {"package.json":package(),"yarn.lock":b"1","pnpm-lock.yaml":b"2"}):
            with self.assertRaises(ValueError):
                cp.require_ready(cp.analyse("org/repo",SHA,files))

    def test_summary_cannot_inject_commands_or_change_revision(self):
        summary=cp.worker_summary(plan())
        for bad in ({"revision":"a"*40},{"detected":["<script>"]},{"required":[]},{"manager":"npm"},
                    {"external":["execute"]},{"fingerprint":"not a hash"},{"workflows":True}):
            with self.assertRaises(ValueError):
                cp.validate_summary(summary|bad,SHA)
        with self.assertRaises(ValueError):
            cp.inspect_git(".", "--help")

    def test_metadata_only_scans_the_pinned_revision(self):
        with TemporaryDirectory() as td:
            root=Path(td)
            def git(*args):
                subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True)
            git("init","--template=","-b","main")
            (root/"package.json").write_bytes(package())
            (root/".env").write_text("secret")
            (root/"public").mkdir()
            (root/"public/app.js").write_text("sensitive code")
            git("add",".")
            git("-c","user.name=foundry","-c","user.email=test@example.invalid","commit","-m","test")
            (root/"package.json").write_bytes(b"dirty")
            rev,files=cp.inspect_git(root)
            self.assertEqual(set(files),{"package.json","public/app.js"})
            self.assertEqual(files["public/app.js"],b"")
            self.assertEqual(cp.require_ready(cp.analyse("owner/repo",rev,files))["profile"],"node")
