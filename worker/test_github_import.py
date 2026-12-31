"""Exercise the host import contract using only temporary Git repositories."""
import base64
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import github_import as gi


def git(root, *args, data=b""):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "user.name=Foundry",
                           "-c", "user.email=foundry@example.invalid", *args], cwd=root, env=env, input=data,
                          capture_output=True, check=True, timeout=20).stdout


class GitHubImportTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(full_name="Example/Personal_finance", default_branch="release/stable", private=True)
        self.pin = "c"*40
        self.tree = dict(truncated=False, tree=[dict(path="src", type="tree", mode="040000"),
                                               dict(path="src/app.js", type="blob", mode="100644", size=32)])
        self.api = self.enterContext(patch.object(gi, "_api", side_effect=self.metadata))

    def metadata(self, cwd, path, error):
        if path == "example/personal_finance":
            return self.meta
        if path == "Example/Personal_finance/git/ref/heads/release/stable":
            return dict(ref="refs/heads/release/stable", object=dict(type="commit", sha=self.pin))
        self.assertEqual(path, "Example/Personal_finance/git/trees/"+self.pin+"?recursive=1")
        return self.tree

    def fetch(self):
        return gi.fetch("example/personal_finance")

    def test_private_and_public_snapshots_transfer_only_one_commit(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        remote = root / "private"
        remote.mkdir()
        git(remote, "init", "--template=", "-b", "release/stable")
        (remote / "old.txt").write_text("past", encoding="utf-8")
        git(remote, "add", ".")
        git(remote, "commit", "-m", "older")
        (remote / "old.txt").unlink()
        (remote / "src").mkdir()
        (remote / "src/app.js").write_bytes(b"throw Error('must never run')\n")
        git(remote, "add", "-A")
        git(remote, "commit", "-m", "tip")
        self.pin = git(remote, "rev-parse", "HEAD").decode().strip()
        original = gi._git

        def offline(directory, *args, **kwargs):
            if args[0] != "fetch":
                return original(directory, *args, **kwargs)
            self.assertEqual(args[-2], "https://github.com/Example/Personal_finance.git")
            self.assertEqual(args[-1], "refs/heads/release/stable:refs/heads/snapshot")
            return git(directory, *args[:-2], remote.resolve().as_uri(), args[-1])

        with patch.object(gi, "_git", side_effect=offline):
            for private in (True, False):
                self.meta["private"] = private
                result = self.fetch()
                self.assertEqual(set(result), {"slug", "commit", "base", "pack"}, result.get("error"))
                self.assertEqual(result["commit"], self.pin)
                self.assertEqual(result["base"], "release/stable")
                self.assertEqual(result["slug"], self.meta["full_name"])
                destination = root / ("private-copy" if private else "public-copy")
                destination.mkdir()
                git(destination, "init", "--template=", "--bare")
                git(destination, "index-pack", "--stdin", data=base64.b64decode(result["pack"], validate=True))
                (destination / "shallow").write_text(self.pin+"\n", encoding="ascii")
                git(destination, "update-ref", "refs/heads/tip", self.pin)
                git(destination, "fsck", "--full", "--no-progress")
                objects = git(destination, "cat-file", "--batch-all-objects", "--batch-check=%(objecttype)").split()
                self.assertEqual(objects.count(b"commit"), 1)
                self.assertEqual(objects.count(b"blob"), 1)
                self.assertEqual(git(destination, "show", self.pin+":src/app.js"), (remote/"src/app.js").read_bytes())
            self.pin = "a"*40
            self.assertEqual(self.fetch(), {"error":gi.MOVED})

    def test_invalid_slugs_never_invoke_github(self):
        for name in (None, 42, [], "https://github.com/x/y", "abc", "owner/.", "owner/..", "owner/.git", "owner/project.json",
                     "evil@github.com/a", "user/name.git#x", "you/it?q", "a/x\n", "-X/r", "x/--help",
                     "user/repo/extra", "a/.%2e", "a/b\\c", "üser/name", "x" * 40 + "/repo"):
            with self.subTest(name=name):
                self.assertEqual(set(gi.fetch(name)), {"error"})
        self.api.assert_not_called()
        with patch.object(gi, "_snapshot", return_value={"ok": True}):
            self.assertEqual(gi.fetch("org/.github"), {"ok": True})
            self.assertEqual(gi.fetch("org/_repo"), {"ok": True})

    def test_reject_renames_or_invalid_ref_before_fetch(self):
        with patch.object(gi, "_git") as command:
            for base in ("-x", "refs/heads//main", "x/../y", "../one", "main.lock", ".unsafe", "x\x00", None):
                self.meta["default_branch"] = base
                self.assertIn("error", self.fetch())
            self.meta.update(default_branch="release/stable", full_name="Mallory/replaced")
            self.assertIn("error", self.fetch())
            command.assert_not_called()

    def test_reject_unsafe_or_oversize_tree_before_git(self):
        valid = self.tree["tree"][-1]
        with patch.object(gi, "_git") as command:
            for entry in ({"mode":"120000"}, {"mode":"160000", "type":"commit"}, {"size": gi.wire.MAX+1},
                          {"path":"a/../b"}, {"path":".git/config"}, {"path":"a/.env"}, {"path":"a/id_rsa"},
                          {"path":".codex/a"}, {"path":"bad\\path"}, {"path":"private.key"}):
                self.tree["tree"] = [{**valid, **entry}]
                self.assertEqual(set(self.fetch()), {"error"})
            self.tree["tree"] = [valid]*5001
            self.assertEqual(self.fetch(), {"error":gi.SIZE})
            self.tree["tree"] = []
            self.assertIn("no files", self.fetch()["error"])
            self.tree.update(tree=[valid],truncated=True)
            self.assertEqual(self.fetch(), {"error":gi.SIZE})
            command.assert_not_called()

    def test_errors_do_not_return_diagnostics(self):
        for exc in (OSError("private diagnostic"), subprocess.TimeoutExpired("private diagnostic", 2),
                    ValueError("private diagnostic"), gi.Rejected(gi.ACCESS)):
            self.api.side_effect = exc
            r = self.fetch()
            self.assertEqual(set(r), {"error"})
            self.assertNotIn("private diagnostic", r["error"])

    def test_git_only_uses_host_credential_helper_and_fixed_https_transport(self):
        with patch.object(gi, "_run", return_value=b"") as cmd:
            gi._git("folder", "init", "--bare")
            args = cmd.call_args.args[0]
            self.assertIn("credential.helper=!gh auth git-credential", args)
            self.assertIn("http.followRedirects=false", args)
            self.assertIn("core.hooksPath="+os.devnull, args)
        with patch.dict(os.environ, {"GH_TOKEN":"secret", "GIT_DIR":"wrong", "OPENAI_API_KEY":"secret"}), \
                patch.object(gi.subprocess, "Popen") as proc:
            proc.return_value.__enter__.return_value.returncode = 0
            with tempfile.TemporaryDirectory() as temp:
                gi._run(["git", "version"], cwd=temp, error=gi.ACCESS, limit=64)
            env = proc.call_args.kwargs["env"]
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
            self.assertEqual(env["GH_HOST"], "github.com")
            self.assertNotIn("secret", env.values())
            self.assertNotIn("GIT_DIR", env)
