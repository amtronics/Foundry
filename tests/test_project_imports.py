"""Test the real dashboard queue, Git pack intake and project worktrees without network access."""
import base64
from http.client import HTTPConnection
from http.server import HTTPServer
import json
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
import uuid

import crew
import factory as f
import project_imports as imports
import project_tasks as tasks
import repository as repo
import server


URL = "https://github.com/org/my_private_repo"


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=f.ROOT)))
        self.enterContext(patch.object(f, "PROJECTS", self.root / "projects"))
        f.PROJECTS.mkdir()

    def pack(self, files=None, branch="release/stable"):
        root = self.root / "source"
        root.mkdir()
        def git(*args, data=b""):
            return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], input=data,
                                  capture_output=True, cwd=root, check=True).stdout
        git("init", "--template=", "-b", branch)
        for name, content in (files or {"package.json": '{"scripts":{"test":"node --test"}}',
                                       "lib.test.js": "require('node:test')('works',()=>{})"}).items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        git("add", ".")
        git("-c", "user.name=Owner", "-c", "user.email=owner@example.invalid", "commit", "-qm", "source")
        pin = git("rev-parse", "HEAD").decode().strip()
        data = git("pack-objects", "--stdout", "--revs", data=(pin+"\n").encode())
        return dict(slug="Org/My_Private_Repo", base=branch, commit=pin, pack=base64.b64encode(data).decode())

    def test_links_and_reserved_paths(self):
        for u in (URL, URL+".git/", "  "+URL+"/  ", URL.replace("https", "HTTPS")):
            self.assertEqual(imports.parse(u), "org/my_private_repo")
        for bad in (None, 4, {}, "git@github.com:org/repo", "http://github.com/org/repo",
                    URL.replace("github.com", "oauth:secret@github.com"), "https://github.com.evil.net/org/repo",
                    "https://github.com/org/..", "https://github.com/org/.git", "https://github.com/org/project.json",
                    URL+"?token=secret", URL+"/tree/main", URL+"#readme", URL+"%2f", URL+"\nX", "https://github.com/o/-x"):
            with self.subTest(value=bad), self.assertRaises(f.Problem):
                imports.enqueue({"url":bad})
        with self.assertRaises(f.Problem):
            imports.enqueue(dict(url=URL,token="secret"))
        self.assertFalse(imports.rows())
        self.assertEqual(imports.enqueue({"url":"https://github.com/AMTRONICS/voiceos"})["project"], "@voiceos")

    def test_queue_private_pack_and_followup(self):
        data = self.pack()
        initial = imports.enqueue({"url":URL})
        self.assertEqual(initial, imports.enqueue({"url": URL.upper()+".git/"}))
        def fetch(slug):
            self.assertEqual(slug, "org/my_private_repo")
            with f.locked():
                row, = imports.rows()
                self.assertEqual(row["status"], "running")
                self.assertNotIn("lease", row)
                self.assertEqual(imports.enqueue({"url":URL}), row)
            return data
        self.assertTrue(imports.tick(fetch, lambda _: None))
        self.assertFalse(imports.tick(fetch, lambda _: None))
        row, = imports.rows()
        self.assertEqual(row["status"], "ready", row["message"])
        self.assertEqual(row["project"], "my-private-repo")
        p = f.load(row["project"])
        self.assertEqual(p["name"], "My Private Repo")
        self.assertEqual(p["repository"]["base"], "release/stable")
        self.assertEqual(p["repository"]["commit"], data["commit"])
        self.assertEqual(repo.git(repo.primary(p),"remote","get-url","origin").strip(),
                         b"https://github.com/Org/My_Private_Repo.git")
        self.assertEqual(repo.snapshot(p,details=True)[1], [])
        self.assertEqual(imports.enqueue({"url":URL})["project"], p["id"])
        self.assertNotIn("pack", (f.PROJECTS / ".imports.json").read_text())
        self.assertEqual(len(tasks.board(p)), 1)
        item = tasks.next_request(p)
        self.assertEqual(tasks.start(p,item), "verify")
        tasks.verify(p,item["id"])
        p = f.load(p["id"])
        self.assertEqual(tasks.board(p)[0]["status"], "passed",tasks.board(p)[0].get("summary"))
        tasks.change(dict(project=p["id"],mode="maintain",title="Edit",brief="Add documentation",
                          request_id=str(uuid.uuid4())))
        p = f.load(p["id"])
        self.assertEqual(tasks.start(p,tasks.next_request(p)), "run")
        self.assertEqual(repo.snapshot(p,details=True)[1], [])
        self.assertEqual(len(tasks.board(p)),2)

    def test_static_site_and_collision(self):
        f.create("My private repo","web","Leave this project intact.")
        data=self.pack({"public/index.html":"<html></html>"}, "trunk")
        imports.enqueue({"url":URL})
        imports.tick(lambda slug:data, lambda _:None)
        row, = imports.rows()
        self.assertEqual(row["project"], "org-my-private-repo", row)
        self.assertEqual(f.load(row["project"])["repository"]["profile"],"static")
        self.assertEqual(f.load("my-private-repo")["template"],"web")

    def test_missing_runner_never_fakes_success(self):
        data=self.pack({"Cargo.toml":"", "README.md":"Rust application."})
        imports.enqueue({"url":URL})
        imports.tick(lambda slug:data, lambda _:None)
        p=f.load(imports.rows()[0]["project"])
        self.assertEqual(p["repository"]["profile"],"unconfigured")
        self.assertTrue(p["repository"]["check_profile"]["blockers"])
        self.assertFalse(tasks.board(p))
        self.assertFalse(p["check"])
        with self.assertRaises(f.Problem):
            crew.control(p,"init")
        with self.assertRaises(f.Problem):
            f.revise(p["id"],"make a change")
        with self.assertRaises(f.Problem):
            tasks.change(dict(project=p["id"],title="Build",brief="add docs",mode="maintain",request_id=str(uuid.uuid4())))

    def test_error_retry_and_recovery(self):
        imports.enqueue({"url":URL})
        imports.tick(lambda _:{"error":"Access unavailable."},lambda _:None)
        row, = imports.rows()
        self.assertEqual(row["message"],"Access unavailable.")
        retry=imports.enqueue({"url":URL})
        self.assertNotEqual(retry["id"],row["id"])
        with self.assertRaises(f.Problem):
            imports.dismiss(retry)
        job=imports._claim()
        with patch.object(imports.time,"time",return_value=job["until"]+1):
            replacement=imports._claim()
        imports._finish(job,error="obsolete")
        self.assertEqual(imports.rows()[0]["status"],"running")
        imports._finish(replacement,error="try again")
        self.assertEqual(imports.dismiss({"id":retry["id"]}),{"id":retry["id"]})
        self.assertEqual(imports.rows(),[])

    def test_rollback_and_wrong_origin(self):
        data=self.pack()
        for reply in (dict(data,slug="someone/else"),dict(data,base="../evil"),dict(data,pack="bogus"),data):
            imports.enqueue({"url":URL})
            with patch.object(repo, "register", side_effect=f.Problem("Cannot register")):
                imports.tick(lambda _:reply,lambda _:None)
            self.assertEqual(imports.rows()[0]["status"],"failed")
            self.assertEqual([p for p in f.PROJECTS.iterdir() if p.is_dir()],[])

    def test_http_origin_token_duplicate_and_dismiss(self):
        http=self.enterContext(HTTPServer(("127.0.0.1",0),server.Handler))
        thread=Thread(target=http.serve_forever,args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        def post(url,body,token=server.TOKEN,origin="same-origin"):
            c=HTTPConnection(*http.server_address,timeout=5)
            try:
                c.request("POST",url,json.dumps(body),{"Content-Type":"application/json",
                          "Sec-Fetch-Site":origin,"X-Factory-Token":token})
                r=c.getresponse()
                return r.status,json.loads(r.read())
            finally:
                c.close()
        body={"url":URL}
        self.assertEqual(post("/api/import",body,token="fake")[0],403)
        self.assertEqual(post("/api/import",body,origin="cross-site")[0],403)
        self.assertEqual(post("/api/import",{"url":URL+"?key=secret"})[0],400)
        self.assertFalse(imports.rows())
        status,item=post("/api/import",body)
        self.assertEqual(status,200)
        self.assertEqual(post("/api/import",body)[1],item)
        imports.tick(lambda _:{"error":"Unavailable."},lambda _:None)
        self.assertEqual(post("/api/import/dismiss",dict(id=item["id"]))[0],200)
        self.assertFalse(imports.rows())
