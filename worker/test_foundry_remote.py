"""Run the complete queue to GitHub handoff with a disposable board and GitHub double."""
import base64
import json
import unittest
from unittest.mock import Mock, patch

import check_profiles
import factory as f
import foundry_remote as remote
import foundry_source as source
import project_tasks
import repo_checks
import repo_handoff
import repository
import templates_worker
from tests import test_foundry_source as fixture
from test_templates_worker import simulated_verification


class RemotePolicyTests(unittest.TestCase):
    def test_only_the_registered_public_repo_is_accepted(self):
        repo = dict(full_name=remote.SLUG, id=1513953646, owner=dict(id=72359346),
                    visibility="public", archived=False, default_branch="main")
        remote.validate_repo(repo)
        for mismatch in (dict(full_name="someone/Foundry"),dict(id=1),dict(owner=dict(id=4)),
                         dict(visibility="private"),dict(archived=True),dict(default_branch="release")):
            with self.assertRaises(ValueError):
                remote.validate_repo(dict(repo, **mismatch))

    def test_no_branch_delete_force_merge_deployment_or_unrelated_github_write(self):
        branch = "codex/foundry-task-"+"a"*16
        sha = "1"*40
        new = dict(head=branch,base="main",draft=True,title="Review foundry-dashboard maintain changes (1 files)",body="")
        remote.validate("pulls",new,None)
        for args in [("git/refs",dict(ref="refs/heads/main",sha=sha),None),
                     ("git/refs/heads/main",dict(sha=sha,force=False),"PATCH"),
                     ("git/refs/heads/"+branch,dict(sha=sha,force=True),"PATCH"),
                     ("git/refs/heads/"+branch,None,"DELETE"),("pulls/3/merge",{},None),
                     ("pulls",dict(new,draft=False),None),("pulls",dict(new,base="another"),None),
                     ("pulls",dict(new,head="another"),None),("pulls",dict(new,labels=[]),None),
                     ("actions/workflows/sample/dispatches",{},None),("deployments",{},None),
                     ("git/trees",dict(tree=[dict(path=".github/test",mode="100644",sha=sha,type="blob")],
                                      base_tree=sha),None)]:
            with self.subTest(path=args[0]), self.assertRaises(ValueError):
                remote.validate(*args)


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture.SourceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        p = self.fixture.connected()
        self.repo = p["repository"]
        self.pin = self.repo["commit"]
        self.tip = None
        self.base_tree = repository.ref(repository.directory(p),"HEAD^{tree}")
        self.commits = {self.pin:dict(tree=dict(sha=self.base_tree))}
        self.open = False
        self.writes = []
        self.enterContext(patch.object(f,"run_tests",simulated_verification))
        self.enterContext(patch.object(repo_checks,"check",self.verify))

    def verify(self,p,files):
        repo_checks.validate(p,files)
        self.assertNotIn(".git",files)
        return dict(passed=True,revision=f.digest(files),count=21,skipped=[],log="Test result",
                    steps=[dict(name=check_profiles.LABELS[k],status="passed") for k in check_profiles.FOUNDRY_STEPS])

    def api(self,slug,path,payload=None,method=None,**unused):
        self.assertEqual(slug,remote.SLUG)
        remote.validate(path,payload,method)
        if payload is not None:
            self.writes.append(path)
        def pr():
            return dict(state="open",number=5,merged=False,draft=True,
                        html_url="https://github.com/"+slug+"/pull/5",
                        head=dict(ref=self.branch,sha=self.tip,repo=dict(full_name=slug)),
                        base=dict(ref="main",sha=self.pin,repo=dict(full_name=slug)))
        if path=="git/ref/heads/main":
            return fixture.ref(dict(commit=self.pin))
        if path=="git/ref/heads/"+self.branch:
            return dict(object=dict(sha=self.tip))
        if path.startswith("git/commits/"):
            return self.commits[path.split("/")[-1]]
        if path.startswith("pulls?"):
            return [pr()] if self.open else []
        if path.startswith("git/matching-refs/heads/"):
            return [dict(ref="refs/heads/"+self.branch,object=dict(sha=self.tip))] if self.tip else []
        if path=="git/blobs":
            return dict(sha=repository.blob(base64.b64decode(payload["content"])))
        if path=="git/trees":
            self.assertEqual(payload,dict(base_tree=self.base_tree,tree=self.entries))
            return dict(sha=self.tree)
        if path=="git/commits":
            parent=self.tip or self.pin
            self.assertEqual(payload["parents"],[parent])
            self.assertEqual(payload["tree"],self.tree)
            sha=("9" if self.tip else "8")*40
            self.commits[sha]=dict(tree=dict(sha=self.tree),parents=[dict(sha=parent)])
            return dict(sha=sha)
        if path=="git/refs/heads/"+self.branch:
            self.assertEqual(method,"PATCH")
            self.assertIs(payload["force"],False)
            self.assertEqual(self.commits[payload["sha"]]["parents"],[dict(sha=self.tip)])
            self.tip=payload["sha"]
            return {}
        if path=="git/refs":
            self.assertEqual(payload["ref"],"refs/heads/"+self.branch)
            self.tip=payload["sha"]
            return {}
        if path=="pulls":
            self.assertEqual(payload["head"],self.branch)
            self.assertIs(payload["draft"],True)
            self.assertNotIn("Make the navigation clearer",str(payload))
            self.open=True
            return pr()
        if path=="pulls/5":
            return pr()
        self.fail(path)

    def ask(self,root,prompt,writable):
        self.assertFalse((root/".git").exists())
        if "Act as Developer" in prompt:
            self.assertTrue(writable)
            (root/"ui/app.js").write_text("second change" if self.open else "navigation change")
        elif "Act as QA engineer" in prompt:
            self.assertTrue(writable)
            (root/"tests/test_navigation.py").write_text("new test fixture" if self.open else "test fixture")
        else:
            self.assertFalse(writable)
        return json.dumps(dict(decision="pass",note="Checked the review fixture."))

    def run_board(self):
        item=fixture.queue()
        def refresh(request):
            self.assertEqual(item,request)
            return source.refresh(request,self.api,Mock(side_effect=AssertionError("No download needed")))
        for _ in range(18):
            if not templates_worker.tick(self.ask,lambda:True,refresh_foundry=refresh):
                break
        p=f.load(source.KEY)
        self.assertEqual(p["stage"],"review",p["events"][-1])
        self.assertEqual(p["pull_request"]["state"],"pending")
        self.assertEqual(p["repository"]["branch"],"codex/foundry-"+item)
        self.branch=p["repository"]["branch"]
        _,self.entries,self.tree=repo_handoff._prepare(p,repository.snapshot(p))
        return p

    def test_queue_to_verified_draft_and_no_duplicate_or_main_writes(self):
        p=self.run_board()
        self.assertEqual(len(self.entries),2)
        follow=fixture.queue()
        self.assertIsNone(project_tasks.next_request(f.load(source.KEY)))
        self.assertFalse(self.writes)
        self.assertTrue(source.reconcile(self.api))
        p=f.load(source.KEY)
        pr=p["pull_request"]
        self.assertEqual((pr["state"],pr["draft"],pr["number"],pr["tree"]),("open",True,5,self.tree))
        self.assertEqual(project_tasks.next_request(p)["id"],follow)
        self.assertEqual((repository.primary(p)/"ui/app.js").read_text(),"version one")
        self.assertFalse(source.reconcile(self.api))
        self.assertEqual(self.writes.count("pulls"),1)
        self.assertEqual(self.writes.count("git/refs"),1)

    def test_revision_advances_the_same_draft_without_force_or_a_new_branch(self):
        self.run_board()
        self.assertTrue(source.reconcile(self.api))
        previous=self.tip
        first=f.load(source.KEY)
        f.revise(source.KEY,"Revise the navigation on this draft.")
        for _ in range(18):
            if not templates_worker.tick(self.ask,lambda:True):
                break
        revised=f.load(source.KEY)
        self.assertEqual(revised["stage"],"review",revised["events"][-1])
        self.assertEqual(revised["repository"]["workdir"],first["repository"]["workdir"])
        _,self.entries,self.tree=repo_handoff._prepare(revised,repository.snapshot(revised))
        self.assertTrue(source.reconcile(self.api))
        result=f.load(source.KEY)["pull_request"]
        self.assertEqual((result["state"],result["draft"],result["number"]),("open",True,5))
        self.assertNotEqual(result["head"],previous)
        self.assertEqual(self.writes.count("pulls"),1)
        self.assertEqual(self.writes.count("git/refs"),1)
        self.assertEqual(self.writes.count("git/refs/heads/"+self.branch),1)

    def test_missing_refresh_never_starts_and_changed_main_never_publishes(self):
        fixture.queue()
        with self.assertRaises(f.Problem):
            templates_worker.tick(self.ask,lambda:True)
        self.assertIsNone(f.load(source.KEY)["run"])
        item=project_tasks.next_request(f.load(source.KEY))
        project_tasks.change(dict(project=source.KEY,id=item["id"]),cancel=True)
        self.run_board()
        self.pin="4"*40
        self.assertFalse(source.reconcile(self.api))
        self.assertFalse(self.writes)
        p=f.load(source.KEY)
        self.assertEqual(p["pull_request"]["state"],"blocked")
        self.assertFalse(source.reconcile(Mock(side_effect=AssertionError("No immediate retry"))))
