"""Automatic checks for standalone sites served directly from public/."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import check_profiles as cp


SLUG = "amtronics/amintronics.uk"
REV = "3" * 40
SITE = {
    "public/index.html": b"<title>Test</title>",
    "public/styles.css": b"body {}",
    "public/script.js": b"void 0",
    "public/preview.png": b"asset",
    "deploy/publish.sh": b"DO_NOT_RUN",
    ".github/workflows/deploy.yml": b"jobs:\n  deploy:\n    steps:\n      - run: PRIVATE_COMMAND\n",
}


class StaticProfile(unittest.TestCase):
    def test_static_site_uses_four_fixed_offline_checks(self):
        plan = cp.public_plan(cp.require_ready(cp.analyse(SLUG, REV, SITE)))
        self.assertEqual((plan["profile"], plan["runner"]), ("static", "vps"))
        self.assertEqual(plan["required"], ["site-html", "site-assets", "site-css", "site-js"])
        self.assertEqual(set(plan["detected"]), {"HTML", "CSS", "JavaScript", "GitHub Actions"})
        self.assertEqual(plan["workflows"], 1)
        self.assertTrue(any("deployment" in w for w in plan["warnings"]))
        self.assertNotIn("PRIVATE_COMMAND", json.dumps(plan))
        self.assertNotIn("DO_NOT_RUN", json.dumps(plan))
        steps = [dict(name=plan["labels"][key], status="passed") for key in plan["required"]]
        self.assertEqual(cp.missing_steps(plan, steps), [])
        self.assertEqual(cp.missing_steps(plan, steps[:-1]), [plan["labels"]["site-js"]])
        with self.assertRaises(ValueError):
            cp.analyse(SLUG, REV, SITE, windows=True)

    def test_editing_the_site_keeps_the_plan_but_ci_changes_are_pinned(self):
        baseline = cp.analyse(SLUG, REV, SITE)
        edited = SITE | {"public/index.html": b"new", "public/styles.css": b"updated",
                         "public/script.js": b"changed", "public/images/more.png": b"new"}
        self.assertEqual(cp.analyse(SLUG, REV, edited), baseline)
        altered = SITE | {".github/workflows/deploy.yml": b"changed"}
        self.assertNotEqual(cp.analyse(SLUG, REV, altered)["fingerprint"], baseline["fingerprint"])

    def test_never_downgrade_application_checks_to_static(self):
        for slug in (cp.HOKM_SLUG.lower(), cp.VOICE_SLUG.upper()):
            with self.subTest(slug=slug), self.assertRaises(ValueError):
                cp.require_ready(cp.analyse(slug, REV, SITE))
        for manifest in (*cp.MANIFESTS, "app/package.json", "tsconfig.json", "composer.json"):
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                cp.require_ready(cp.analyse(SLUG, REV, SITE | {manifest: b"{}"}))
        node = SITE | {"package.json": b'{"scripts":{"test":"node --test"}}'}
        self.assertEqual(cp.require_ready(cp.analyse(SLUG, REV, node))["profile"], "node")
        with self.assertRaises(ValueError):
            cp.require_ready(cp.analyse(SLUG, REV, {"index.html": b"no public directory"}))

    def test_git_inspection_matches_full_snapshot_without_reading_site_contents(self):
        files = {"public/index.html": b"title", "public/js/app.mjs": b"private",
                 "public/css/theme.css": b"styles", ".github/workflows/deploy.yml": b"jobs: {}"}
        with TemporaryDirectory() as td:
            root = Path(td)
            def git(*args):
                subprocess.run(["git", "-C", td, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                *args], capture_output=True, check=True)
            git("init", "--template=", "-b", "main")
            for name, data in files.items():
                (root/name).parent.mkdir(parents=True, exist_ok=True)
                (root/name).write_bytes(data)
            git("add", ".")
            git("commit", "-m", "baseline")
            (root/"package.json").write_bytes(b"uncommitted")
            rev, inputs = cp.inspect_git(root)
            self.assertEqual(inputs, {k: b"" if k.startswith("public/") else v for k, v in files.items()})
            self.assertEqual(cp.analyse("owner/site", rev, inputs), cp.analyse("owner/site", rev, files))
            git("add", "package.json")
            git("commit", "-m", "manifest")
            rev, inputs = cp.inspect_git(root)
            with self.assertRaises(ValueError):
                cp.require_ready(cp.analyse("owner/site", rev, inputs))
