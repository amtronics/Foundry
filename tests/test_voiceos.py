"""Queue integration tests against an isolated sqlite database, without external services."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from unittest import TestCase, mock
import uuid

import factory as f
import voiceos as queue
import gateway


SHA = "a" * 40
BRANCH = "codex/foundry-baseline-a123"
PR = "https://github.com/amtronics/VoiceOS/pull/123"
AGENTS = [{"name": "QA", "status": "passed", "summary": "Isolated worktree"},
          {"name": "Independent reviewer", "status": "passed", "summary": "Clean"}]
CHECKS = [{"name": "Vitest", "status": "passed", "summary": "Passed"}]


class VoiceOSQueue(TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = mock.patch.object(f, "ROOT", Path(directory.name))
        root.start()
        self.addCleanup(root.stop)

    def add(self, mode="verify", **other):
        body = dict(title="VoiceOS", brief="Check the test baseline", mode=mode,
                    request_id=str(uuid.uuid4()))
        body.update(other)
        return queue.create(body)["id"]

    def claim(self):
        data = queue.worker({"action": "claim", "revision": SHA})
        return dict(id=data["task"]["id"], lease=data["lease"])

    def test_empty_and_heartbeat(self):
        fresh = queue.workspace()
        self.assertEqual(fresh["tasks"], [])
        self.assertEqual(fresh["slug"], "amtronics/VoiceOS")
        self.assertEqual(fresh["base"], "main")
        self.assertEqual(fresh["last_seen"], "")
        queue.worker(dict(action="heartbeat", revision=SHA))
        ws = queue.worker(dict(action="status"))
        self.assertTrue(ws["last_seen"])
        self.assertEqual(ws["revision"], SHA)
        self.assertEqual(queue.worker(dict(action="claim")), {"task": None, "lease": ""})

    def test_idempotent_create_and_cancel(self):
        rid = str(uuid.uuid4())
        key = self.add(request_id=rid)
        self.assertEqual(self.add(request_id=rid), key)
        with self.assertRaises(f.Problem):
            self.add(request_id=rid, title="Different job")
        self.assertEqual(queue.cancel({"id": key}), {"id": key})
        self.assertEqual(self.add(request_id=rid), key)
        self.assertEqual(queue.worker(dict(action="claim"))["task"], None)
        self.assertEqual(queue.workspace()["tasks"][0]["status"], "cancelled")

    def test_constraints(self):
        for kwargs in (dict(title=""), dict(title="a"*101), dict(brief=" "), dict(brief="x"*4001),
                       dict(mode="deploy"), dict(request_id="broken"), dict(branch="main"),
                       dict(title="line\x00"), dict(brief="\udfff"), dict(mode=[])):
            with self.subTest(kwargs=list(kwargs)), self.assertRaises(f.Problem):
                self.add(**kwargs)
        for body in ([], {}, dict(action="deploy"), dict(action="heartbeat", revision="main"),
                     dict(action="claim", lease=True), dict(action="peek", id="test")):
            with self.assertRaises(f.Problem):
                queue.worker(body)
        self.assertEqual(queue.workspace()["tasks"], [])

    def test_serial_fifo_leases_private(self):
        first, second = self.add(), self.add()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: queue.worker({"action": "claim"}), range(6)))
        claim, = [r for r in results if r["task"]]
        self.assertEqual(claim["task"]["id"], first)
        self.assertEqual([t["id"] for t in queue.workspace()["tasks"]], [second, first])
        self.assertNotIn(claim["lease"], json.dumps(queue.workspace()))
        self.assertNotIn("lease", claim["task"])
        dbpath = f.ROOT / ".cloud" / "voiceos.sqlite"
        self.assertNotIn(claim["lease"].encode(), dbpath.read_bytes())
        with self.assertRaises(f.Problem):
            queue.cancel({"id": first})
        self.assertEqual(queue.worker(dict(action="peek", revision=SHA)),
                         {"running": 1, "queued": 1, "revision": SHA})
        self.assertTrue(queue.workspace()["last_seen"])

    def test_wrong_or_expired_lease_cannot_change_work(self):
        self.add()
        data = self.claim()
        for change in (dict(lease="x"*43), dict(lease=""), dict(id="voiceos-111111111111"),
                       dict(summary=data["lease"])):
            with self.assertRaises(f.Problem):
                queue.worker({"action": "progress", **data, **change})
        with mock.patch.object(queue.time, "time", return_value=queue.time.time()+3700):
            with self.assertRaises(f.Problem):
                queue.worker(dict(action="progress", **data))
            self.assertEqual(queue.worker(dict(action="claim"))["task"], None)
            self.assertEqual(queue.workspace()["tasks"][0]["status"], "blocked")
        with self.assertRaises(f.Problem):
            queue.worker(dict(action="finish", status="failed", **data))

    def test_heartbeat_renews_and_preserves_agent_progress(self):
        now = queue.time.time()
        self.add()
        data = self.claim()
        queue.worker(dict(action="progress", phase="Checking", agents=AGENTS, branch=BRANCH, **data))
        with mock.patch.object(queue.time, "time", return_value=now+3400):
            queue.worker(dict(action="heartbeat", **data))
        with mock.patch.object(queue.time, "time", return_value=now+3700):
            queue.worker(dict(action="finish", status="passed", checks=CHECKS, **data))
        task = queue.workspace()["tasks"][0]
        self.assertEqual(task["agents"], AGENTS)
        self.assertEqual(task["branch"], BRANCH)
        self.assertEqual(task["status"], "passed")
        self.assertEqual(task["pr_url"], "")
        with self.assertRaises(f.Problem):
            queue.worker(dict(action="finish", status="failed", **data))

    def test_failure_before_checkout_allows_next_claim(self):
        self.add()
        second = self.add()
        data = self.claim()
        queue.worker(dict(action="finish", status="failed", summary="Checkout failed", **data))
        self.assertEqual(self.claim()["id"], second)

    def test_pass_requires_agent_review_and_green_checks(self):
        self.add()
        data = self.claim()
        finish = dict(action="finish", branch=BRANCH, status="passed", checks=CHECKS, agents=AGENTS, **data)
        for override in (dict(checks=[]), dict(agents=[]), dict(agents=AGENTS[:1]), dict(agents=AGENTS[1:]),
                         dict(checks=[dict(CHECKS[0], status="skipped")]), dict(revision="b"*40),
                         dict(agents=AGENTS*2), dict(branch="main"), dict(branch="codex/other"),
                         dict(pr_url=PR), dict(status="review", pr_url=PR), dict(status="deployed"),
                         dict(status="failed", agents=[{"name": "test", "status": "other"}])):
            with self.subTest(override=override), self.assertRaises(f.Problem):
                queue.worker({**finish, **override})
        self.assertEqual(queue.workspace()["tasks"][0]["status"], "running")
        self.assertEqual(queue.worker(finish)["status"], "passed")

    def test_only_exact_repository_links(self):
        self.add(mode="extend")
        data = self.claim()
        queue.worker(dict(action="progress", branch=BRANCH, **data))
        finish = dict(action="finish", status="review", checks=CHECKS, agents=AGENTS, **data)
        for bad in ("", PR+"/files", PR+"?a=b", PR.replace("VoiceOS", "Other"), "javascript:alert(1)",
                    PR.replace("github.com", "github.com.invalid"), PR.replace("https:", "http:")):
            with self.assertRaises(f.Problem):
                queue.worker(dict(finish, pr_url=bad))
        with self.assertRaises(f.Problem):
            queue.worker(dict(action="progress", branch=BRANCH+"2", **data))
        self.assertEqual(queue.worker(dict(finish, pr_url=PR))["status"], "review")
        self.assertEqual(queue.workspace()["tasks"][0]["pr_url"], PR)

    def test_live_handler_separates_browser_and_worker(self):
        """No real TLS, user credentials, GitHub request or production database."""
        from http.client import HTTPConnection
        from http.server import HTTPServer
        from threading import Thread

        work = f.ROOT / "projects"
        worker_key = f.ROOT / "worker-key"
        worker_key.write_text("b" * 64)
        with mock.patch.object(f, "PROJECTS", work), mock.patch.object(gateway, "STATE", f.ROOT), \
             mock.patch.object(gateway, "WORKER_KEY", worker_key), \
             HTTPServer(("127.0.0.1", 0), gateway.PrivateDashboard) as server:
            loop = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            loop.start()
            try:
                def send(url, headers, body=None, expected=200):
                    c = HTTPConnection(*server.server_address, timeout=3)
                    fixed = {"Host": gateway.HOST, "X-Forwarded-Proto": "https",
                             "Content-Type": "application/json"}
                    try:
                        c.request("GET" if body is None else "POST", url,
                                  json.dumps(body) if body is not None else None, fixed | headers)
                        response = c.getresponse()
                        self.assertEqual(response.status, expected)
                        return json.loads(response.read())
                    finally:
                        c.close()

                gateway.session("new", "t" * 43)
                owner = {"Cookie": gateway.COOKIE + "=" + "t" * 43, "Origin": gateway.BASE}
                agent = {"X-Foundry-Worker": "b" * 64}
                endpoint = "/api/voiceos/worker"
                new = "/api/voiceos/new"
                payload = dict(title="Test", brief="Read only", mode="verify", request_id=str(uuid.uuid4()))
                send("/api/workspace", agent, expected=401)
                send(new, agent, payload, expected=403)
                send(new, owner, payload, expected=403)
                owner["X-Factory-Token"] = send("/api/workspace", owner)["token"]
                key = send(new, owner, payload)["id"]
                for headers in ({}, owner, {"X-Foundry-Worker": "c" * 64}, agent | owner,
                                agent | {"Sec-Fetch-Site": "same-origin"}, agent | {"Origin": gateway.BASE}):
                    send(endpoint, headers, {"action": "claim"}, expected=403)
                # The VPS performs all work locally. Even an old worker key cannot claim via HTTP.
                for action in ("status", "peek", "claim", "finish"):
                    send(endpoint, agent, {"action": action}, expected=403)
                send("/api/tasks/new", agent, payload | {"project": "@voiceos"}, expected=403)
                self.assertEqual(queue.worker({"action": "peek"})["queued"], 1)
                claim = queue.worker({"action": "claim", "revision": SHA})
                self.assertEqual(claim["task"]["id"], key)
                current = send("/api/workspace", owner)
                self.assertEqual(current["voiceos"]["tasks"][0]["status"], "running")
                self.assertNotIn(claim["lease"], json.dumps(current))
                self.assertNotIn(agent["X-Foundry-Worker"], json.dumps(current))
                queue.worker(dict(action="finish", id=key, lease=claim["lease"],
                                    status="passed", agents=AGENTS, checks=CHECKS, branch=BRANCH))
                self.assertEqual(send("/api/workspace", owner)["voiceos"]["tasks"][0]["status"], "passed")
            finally:
                server.shutdown()
                loop.join()
