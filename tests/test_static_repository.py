"""Exercise a static site's clean import, dashboard task and installed offline checks."""
from copy import deepcopy
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

import check_profiles as cp
import factory as f
import project_tasks as tasks
import repo_checks
import repository


class StaticWebsiteTests(unittest.TestCase):
    def setUp(self):
        lab = self.enterContext(TemporaryDirectory(dir=f.ROOT))
        self.enterContext(patch.object(f, "PROJECTS", Path(lab) / "projects"))
        root = f.folder("site") / "site.uk"
        (root / "public").mkdir(parents=True)

        def git(*args):
            subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root,
                           capture_output=True, check=True)
        git("init", "-q", "--template=", "-b", "main")
        git("remote", "add", "origin", "https://github.com/example/site.uk.git")
        (root / "public/index.html").write_text(
            '<!doctype html><html><head><title>Home</title><link rel="stylesheet" href="style.css"></head>'
            '<body><a href="#intro" id="intro">Start</a><script src="index.js"></script></body></html>')
        (root / "public/style.css").write_text("body { color: red }")
        (root / "public/index.js").write_text('throw new Error("never execute this file")')
        git("add", ".")
        git("-c", "user.email=test@example.invalid", "-c", "user.name=Test", "commit", "-qm", "base")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        tree = root.parent / "site.uk-worktrees" / "import-site"
        git("worktree", "add", "-qb", "codex/import-site", str(tree))
        self.p = repository.register("Example", "site", "example/site.uk", "maintain", "auto",
                                     "Maintain the personal website.", existing="import-site", hold=True)
        self.files = repository.snapshot(self.p)

    def test_import_and_read_only_queue_verification(self):
        self.assertTrue(tasks.held_registration(self.p))
        self.assertEqual(tasks.board(self.p), [])
        cfg = self.p["repository"]
        self.assertEqual(cfg["profile"], "static")
        self.assertEqual(repo_checks.validate(self.p, self.files), (False, {}))
        job = tasks.change(dict(project="site", mode="verify", title="Initial verification",
                                brief="Check the site without edits.", request_id=str(uuid.uuid4())))
        p = f.load("site")
        self.assertEqual(tasks.start(p, tasks.next_request(p)), "verify")
        tasks.verify(p, job["id"])
        p = f.load("site")
        row, = tasks.board(p)
        self.assertEqual(row["status"], "passed", row.get("summary"))
        self.assertGreater(row["count"], 4)
        self.assertFalse(cp.missing_steps(cfg["check_profile"], row["checks"]))
        self.assertTrue(tasks.held_registration(p))
        self.assertIsNone(tasks.next_request(p))
        self.assertEqual(repository.snapshot(p, details=True), (self.files, []))

    def test_static_checks_cannot_be_shortened_or_substituted(self):
        p = deepcopy(self.p)
        p["repository"]["check_profile"]["required"].pop()
        with self.assertRaises(f.Problem):
            repo_checks.validate(p, self.files)
        del p["repository"]["check_profile"]
        with self.assertRaises(f.Problem):
            repo_checks.validate(p, self.files)
        for path in ("public/../stray", ".env", "package.json"):
            with self.subTest(path=path), self.assertRaises(f.Problem):
                repo_checks.validate(self.p, {**self.files, path: b"{}"})
        for bad in (b"0\n", b"1\n2\n", b"", b"-2\n"):
            with self.assertRaises(f.Problem):
                repo_checks.static_result(self.files, bad)
        with self.assertRaisesRegex(f.Problem, "Static website checks"):
            repo_checks.check(self.p, {**self.files, "public/index.js": b"function {"})
