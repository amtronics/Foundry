"""Self-maintenance with real disposable Git objects and no network or live workspace."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

import check_profiles
import crew
import factory as f
import foundry_source as source
import project_imports
import project_tasks as tasks
import repository
import repo_checks
from tests import test_project_imports

KEY = source.KEY


def source_pack(version="version one", *, omit=None):
    with tempfile.TemporaryDirectory(dir=f.ROOT) as tmp:
        source_files = {name: version for name in check_profiles.FOUNDRY_INPUTS}
        if omit:
            del source_files[omit]
        data = test_project_imports.ImportTests.pack(SimpleNamespace(root=Path(tmp)), source_files, "main")
        return dict(data, slug=source.SLUG)


def ref(data):
    return dict(ref="refs/heads/main", object=dict(type="commit", sha=data["commit"]))


def queue(mode="maintain"):
    return tasks.change(dict(project=KEY, mode=mode, title="Update navigation",
                             brief="Make the navigation clearer.", request_id=str(uuid.uuid4())))["id"]


class SourceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=f.ROOT)))
        self.enterContext(patch.object(f, "PROJECTS", root / "projects"))
        f.PROJECTS.mkdir()
        p = f.create("Foundry dashboard", "web", "Dashboard", key=KEY)
        self.old = f.digest(f.snapshot(KEY))
        p["check"] = dict(passed=True, count=17, revision=self.old, log="Passed")
        run = crew.make_run(crew.settings({}))
        run.update(state="review", request=dict(id="old-dashboard", title="Redesign", brief="Update the dashboard.",
                                              mode="maintain", created=tasks.now()))
        for entry in run["tasks"]:
            entry.update(state="done", note="Checked")
        p.update(run=run, review="Checked dashboard")
        f.record(p, "review", "Dashboard ready for review.")
        self.first = source_pack()

    def adopt(self):
        return source.adopt(self.first, self.old, self.first["commit"])

    def connected(self):
        p = self.adopt()
        first = tasks.next_request(p)
        tasks.change(dict(project=KEY, id=first["id"]), cancel=True)
        return f.load(KEY)

    def test_adopt_preserves_history_and_source_and_import_resolves_same_board(self):
        p = self.adopt()
        self.assertTrue(source.connected(p))
        self.assertEqual(p["repository"]["commit"], self.first["commit"])
        self.assertEqual(f.status(p)["repository"]["changes"], [])
        self.assertEqual(tasks.next_request(p)["mode"], "verify")
        self.assertTrue(any(row["id"] == "old-dashboard" and row["count"] == 17 for row in tasks.board(p)))
        self.assertEqual(f.digest(f.read_files(f.folder(KEY) / "app")), self.old)
        self.assertEqual(project_imports.enqueue({"url": "https://github.com/amtronics/Foundry.git"})["project"], KEY)
        self.assertEqual(repository.owner(p, "worker/test_service.py"), "tests")
        self.assertEqual(repository.owner(p, "worker/service.py"), "build")
        self.assertFalse(repository.editable(".github/workflows/publish.yml"))
        with self.assertRaises(f.Problem):
            self.adopt()

    def test_refuse_changed_board_busy_queue_wrong_repo_or_missing_sources(self):
        p = f.load(KEY)
        saved = (f.folder(KEY) / "project.json").read_bytes()
        for data, old, sha in ((self.first,"0"*64,self.first["commit"]),
                              (self.first,self.old,"2"*40),
                              (dict(self.first,slug="Example/Another"),self.old,self.first["commit"])):
            with self.assertRaises(ValueError):
                source.adopt(data,old,sha)
            self.assertEqual((f.folder(KEY) / "project.json").read_bytes(), saved)
        incomplete = source_pack(omit="worker/service.py")
        with self.assertRaises(ValueError):
            source.adopt(incomplete,self.old,incomplete["commit"])
        self.assertEqual(f.load(KEY), p)
        queue()
        with self.assertRaises(f.Problem):
            self.adopt()

    def test_new_base_keeps_prior_branch_and_can_open_old_diff(self):
        p = self.connected()
        old_tree = repository.directory(p)
        old = p["repository"].copy()
        (old_tree / "ui/app.js").write_text("example modification")
        p.setdefault("task_history", []).append(dict(id="old-diff", branch=old["branch"], revision=old["commit"],
                verified_snapshot=f.digest(repository.snapshot(p)), status="passed", updated=tasks.now()))
        f.record(p, "idle", "Verified fixture")
        item = queue()
        second = source_pack("version two")
        self.assertTrue(source.refresh(item,lambda *_:ref(second),lambda slug:second))
        updated = f.load(KEY)
        self.assertNotEqual(old["commit"], updated["repository"]["commit"])
        self.assertEqual(repository.snapshot(updated)["ui/app.js"], b"version two")
        self.assertIn("example modification",tasks.saved_diff(updated, "old-diff")["text"])
        self.assertEqual((old_tree / "ui/app.js").read_text(),"example modification")
        task = tasks.next_request(updated)
        self.assertEqual(tasks.start(updated,task),"run")
        active = f.load(KEY)
        self.assertEqual(active["repository"]["branch"],"codex/foundry-"+item)
        self.assertNotEqual(repository.directory(active),repository.primary(active))
        self.assertTrue(repository.directory(active).is_relative_to(f.folder(KEY)))
        self.assertEqual(repository.snapshot(active)["ui/app.js"],b"version two")
        self.assertFalse(source.refresh(item,Mock(),Mock()))

    def test_same_pin_avoids_download_and_cancellation_does_not_consume_next_item(self):
        self.connected()
        item = queue()
        unexpected = Mock(side_effect=AssertionError("Unnecessary checkout"))
        self.assertTrue(source.refresh(item,lambda *_:ref(self.first),unexpected))
        second = source_pack("new")
        another = queue()
        def fetch(slug):
            with f.locked():
                tasks.change(dict(project=KEY,id=item),cancel=True)
            return second
        self.assertFalse(source.refresh(item,lambda *_:ref(second),fetch))
        p = f.load(KEY)
        self.assertEqual(tasks.next_request(p)["id"],another)
        self.assertEqual(p["repository"]["commit"],self.first["commit"])

    def test_unavailable_or_moving_base_blocks_instead_of_editing_a_stale_checkout(self):
        p = self.connected()
        item = queue()
        second = source_pack("different revision")
        self.assertFalse(source.refresh(item,lambda *_:ref(second),lambda slug:self.first))
        saved = f.load(KEY)
        self.assertEqual(saved["repository"],p["repository"])
        self.assertEqual(saved["requests"][-1]["status"],"blocked")
        self.assertFalse(saved.get("run"))

    def test_no_private_content_or_unrelated_destination_in_a_public_draft(self):
        p = self.connected()
        with self.assertRaises(f.Problem):
            source.public_changes(p, {}, [])
        p["repository"]["branch"]="codex/foundry-task-"+"a"*16
        for name, content in [("projects/task.txt",b"x"),("notes.sqlite",b"0"),("secrets/a.txt",b"x"),
                              ("a.py", b"ghp_"+b"a"*36),("a.py", b"-----BEGIN "+b"PRIVATE KEY-----")]:
            with self.assertRaises(f.Problem):
                source.public_changes(p,{name:content},[{"path":name}])
        source.public_changes(p,{"ui/app.js":b"console.log('example')"},[{"path":"ui/app.js"}])
        p["repository"]["slug"]="other/Foundry"
        with self.assertRaises(f.Problem):
            source.public_changes(p, {}, [])

    def test_repository_profile_cannot_be_impersonated_or_silently_downgraded(self):
        p = self.connected()
        files = repository.snapshot(p)
        repo_checks.validate(p,files)
        for fields in [dict(slug="example/Foundry"),dict(base="elsewhere"),dict(profile="node"),
                       dict(check_profile={})]:
            with self.assertRaises(f.Problem):
                repo_checks.validate(dict(p,repository=dict(p["repository"],**fields)),files)
        del files["tests/dashboard.test.cjs"]
        with self.assertRaises(f.Problem):
            repo_checks.validate(p,files)
