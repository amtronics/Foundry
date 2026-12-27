"""Exercise the release workflow with real test runners and disposable projects."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import factory


SAMPLES = {
    "python": {
        "main.py": "def double(x): return x * 2\n",
        "test_main.py": (
            "import unittest, main\n"
            "class Example(unittest.TestCase):\n"
            "    def test_double(self): self.assertEqual(main.double(3), 6)\n"
        ),
    },
    "web": {
        "app.js": "if (typeof module !== 'undefined') module.exports = x => x * 2;\n",
        "app.test.js": (
            "const test = require('node:test');\n"
            "const assert = require('node:assert/strict');\n"
            "test('double', () => assert.equal(require('./app.js')(3), 6));\n"
        ),
    },
}


class FactoryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=factory.ROOT)
        self.addCleanup(temp.cleanup)
        projects = patch.object(factory, "PROJECTS", Path(temp.name))
        projects.start()
        self.addCleanup(projects.stop)

    def prepare(self, key):
        factory.create(key, key, "Double an input number.")
        factory.start(key, "Implement double and test an integer.")
        app = factory.folder(key) / "app"
        (app / "README.md").write_text("Call double(x) to multiply x by two.")
        for name, content in SAMPLES[key].items():
            (app / name).write_text(content)
        return app

    def test_starters_require_plan_docs_code_and_tests(self):
        for key in SAMPLES:
            with self.subTest(key=key):
                factory.create(key, key, "Double an input number.")
                app = factory.folder(key) / "app"
                with self.assertRaisesRegex(factory.Problem, "plan"):
                    factory.verify(key)
                factory.start(key, "Double an integer.")
                with self.assertRaisesRegex(factory.Problem, "README"):
                    factory.verify(key)
                (app / "README.md").write_text("Double an integer.")
                with self.assertRaisesRegex(factory.Problem, "Implement"):
                    factory.verify(key)
                source = "main.py" if key == "python" else "app.js"
                (app / source).write_text(SAMPLES[key][source])
                with self.assertRaisesRegex(factory.Problem, "tests"):
                    factory.verify(key)
                with self.assertRaises(factory.Problem):
                    factory.submit(key, "Premature submission")

    def test_package_contains_exact_verified_files_for_both_runners(self):
        for key in SAMPLES:
            with self.subTest(key=key):
                app = self.prepare(key)
                expected = {p.name: p.read_bytes() for p in app.iterdir()}
                (app / ".env").write_text("do not ship")
                checked = factory.verify(key)
                self.assertEqual(checked["check"]["count"], 1)
                self.assertEqual(checked["stage"], "verified")
                review = factory.status(factory.submit(key, "Checked doubling."))
                self.assertEqual(review["stage"], "review")
                result = factory.approve(key, review["version"])
                self.assertEqual(result["stage"], "released")
                release, = result["releases"]
                path = factory.folder(key) / release["name"]
                self.assertEqual(release["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
                with ZipFile(path) as archive:
                    self.assertEqual({n: archive.read(n) for n in archive.namelist()}, expected)
                (app / "change.txt").write_text("Further editing")
                self.assertEqual(factory.status(factory.load(key))["stage"], "changed")
                with self.assertRaises(factory.Problem):
                    factory.approve(key, review["version"])

    def test_failed_tests_block_review_until_fixed(self):
        app = self.prepare("python")
        (app / "main.py").write_text("def double(x): return x\n")
        with self.assertRaises(factory.Problem):
            factory.verify("python")
        failed = factory.load("python")
        self.assertEqual(failed["stage"], "failed")
        self.assertIn("AssertionError", failed["check"]["log"])
        with self.assertRaises(factory.Problem):
            factory.submit("python", "Broken")
        (app / "main.py").write_text(SAMPLES["python"]["main.py"])
        self.assertEqual(factory.verify("python")["stage"], "verified")

    def test_feedback_and_source_edits_invalidate_approval(self):
        app = self.prepare("python")
        factory.verify("python")
        old = factory.status(factory.submit("python", "Initial review"))
        queued = factory.revise("python", "Clarify the review")
        self.assertEqual(queued["feedback"], ["Clarify the review"])
        self.assertEqual(queued["stage"], "queued")
        self.assertIsNone(queued["check"])
        factory.start("python", "Review again.")
        factory.verify("python")
        current = factory.status(factory.submit("python", "Three doubles to six."))
        with self.assertRaises(factory.Problem):
            factory.approve("python", old["version"])
        (app / "main.py").write_text("def double(x): return x\n")
        with self.assertRaises(factory.Problem):
            factory.approve("python", current["version"])
        self.assertEqual(factory.load("python")["releases"], [])

    def test_placeholder_test_file_is_not_a_test(self):
        app = self.prepare("web")
        (app / "app.test.js").write_text("// Tests to come\n")
        with self.assertRaises(factory.Problem):
            factory.verify("web")

    def test_skips_block_verification_even_if_another_test_passes(self):
        cases = {
            "python": ("test_main.py", "    @unittest.skip('todo')\n    def test_later(self): pass\n"),
            "web": ("app.test.js", "test.skip('later', () => {});\n"),
        }
        for key, (name, extra) in cases.items():
            with self.subTest(key=key):
                app = self.prepare(key)
                (app / name).write_text(SAMPLES[key][name] + extra)
                with self.assertRaisesRegex(factory.Problem, "skipped"):
                    factory.verify(key)

    def test_missing_dependency_in_release_blocks_verification(self):
        app = self.prepare("python")
        (app / ".factor").write_text("2")
        (app / "main.py").write_text(
            "from pathlib import Path\n"
            "def double(x): return x * int(Path('.factor').read_text())\n"
        )
        with self.assertRaises(factory.Problem):
            factory.verify("python")

    def test_path_validation_and_link_rejection(self):
        for key in ("../other", "/absolute", "a/b", ".", ""):
            with self.subTest(key=key), self.assertRaises(factory.Problem):
                factory.folder(key)
        app = self.prepare("python")
        (app / "link.json").symlink_to("../project.json")
        with self.assertRaises(factory.Problem):
            factory.snapshot("python")
        (factory.PROJECTS / "alias").symlink_to(app.parent)
        with self.assertRaises(factory.Problem):
            factory.load("alias")
