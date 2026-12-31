"""Exercise the dashboard over loopback with an isolated project directory."""
from http.client import HTTPConnection
from http.server import HTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
import uuid
from unittest.mock import patch
from zipfile import ZipFile

import factory
from server import Handler
from tests.test_factory import SAMPLES


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory(dir=factory.ROOT))
        self.enterContext(patch.object(factory, "PROJECTS", Path(temp)))
        self.enterContext(patch.object(Handler, "log_message"))
        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Handler))
        self.address = server.server_address
        worker = Thread(target=server.serve_forever, args=(0.01,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.token = self.request("/api/workspace")["token"]
        self.brief = dict(name="Double", template="web", brief="Double the input.")

    def request(self, path, body=None, status=200, headers=None):
        connection = HTTPConnection(*self.address, timeout=5)
        try:
            if body is None:
                connection.request("GET", path)
            else:
                fields = {"Content-Type": "application/json", "X-Factory-Token": self.token}
                connection.request("POST", path, json.dumps(body), fields | (headers or {}))
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data[:300])
            if response.headers.get_content_type() == "application/json":
                return json.loads(data)
            return response.headers, data
        finally:
            connection.close()

    def prepare_review(self):
        self.assertEqual(self.request("/api/new", self.brief), {"id": "double"})
        factory.start("double", "Implement double and check the result.")
        app = factory.folder("double") / "app"
        for name, text in SAMPLES["web"].items():
            (app / name).write_text(text)
        (app / "README.md").write_text("Use double(x) to double a number.")
        factory.verify("double")
        factory.submit("double", "Checked doubling.")
        project, = self.request("/api/workspace")["projects"]
        return dict(id="double", version=project["version"])

    def test_project_queue_scopes_requests_and_keeps_approval_intact(self):
        self.prepare_review()
        before = factory.load("double")
        task = dict(project="double", title="Read-only test run", brief="Verify it",
                    mode="verify", request_id=str(uuid.uuid4()))
        for headers in [{"X-Factory-Token": ""}, {"Sec-Fetch-Site": "cross-site"}]:
            self.request("/api/tasks/new", task, 403, headers)
        self.assertNotIn("requests", factory.load("double"))
        self.request("/api/tasks/new", dict(task, action="claim"), 400)
        first = self.request("/api/tasks/new", task)
        self.assertEqual(first, self.request("/api/tasks/new", task))
        self.request("/api/tasks/new", dict(task, title="Another brief"), 400)
        self.request("/api/tasks/cancel", dict(project="another", **first), 400)
        self.request("/api/tasks/cancel", dict(project="double", **first), 403, {"X-Factory-Token": ""})
        view = self.request("/api/workspace")
        self.assertIn("status", view["worker"])
        self.assertNotIn(task["request_id"], json.dumps(view))
        self.assertNotIn("requests", view["projects"][0])
        self.assertEqual(self.request("/api/tasks/cancel", dict(project="double", **first)), first)
        self.request("/api/tasks/cancel", dict(project="double", **first), 400)
        view = self.request("/api/workspace")["projects"][0]
        self.assertEqual(next(t for t in view["tasks"] if t["id"] == first["id"])["status"], "cancelled")
        for field in ("stage", "check", "review", "releases"):
            self.assertEqual(view[field], before[field])

    def test_mutations_require_dashboard_token_and_same_origin_json(self):
        for headers in [{"X-Factory-Token": ""}, {"Sec-Fetch-Site": "cross-site"},
                        {"Content-Type": "text/plain"}]:
            with self.subTest(headers=headers):
                self.request("/api/new", self.brief, 403, headers)
        self.assertEqual(self.request("/api/workspace")["projects"], [])

    def test_new_project_exposes_app_source_but_no_metadata_or_preview(self):
        self.request("/api/new", self.brief)
        project, = self.request("/api/workspace")["projects"]
        self.assertEqual(project["stage"], "queued")
        source = self.request("/source/double/index.html")
        self.assertIn("Double", source["text"])
        self.assertEqual(source["revision"], project["revision"])
        self.request("/source/double/project.json", status=404)
        self.request("/preview/double/index.html", status=404)

    def test_source_changes_invalidate_preview_and_stale_decisions(self):
        decision = self.prepare_review()
        headers, data = self.request("/preview/double/index.html")
        self.assertEqual(headers.get_content_type(), "text/html")
        self.assertIn("sandbox", headers["Content-Security-Policy"])
        self.assertIn("allow-forms", headers["Content-Security-Policy"])
        self.assertIn("form-action 'none'", headers["Content-Security-Policy"])
        self.assertNotIn("allow-same-origin", headers["Content-Security-Policy"])
        (factory.folder("double") / "app/index.html").write_bytes(data + b"\n")
        self.request("/preview/double/index.html", status=404)
        self.request("/api/approve", decision, 400)
        self.request("/api/revise", dict(decision, note="Redo"), 400)
        self.assertEqual(factory.load("double")["stage"], "review")

    def test_only_intact_approved_archives_are_downloadable(self):
        decision = self.prepare_review()
        url = "/download/double/double-v1.zip"
        self.request(url, status=404)
        self.request("/api/approve", decision)
        headers, data = self.request(url)
        self.assertEqual(headers.get_content_type(), "application/zip")
        with ZipFile(BytesIO(data)) as archive:
            self.assertEqual(archive.read("app.js"), SAMPLES["web"]["app.js"].encode())
            self.assertNotIn("project.json", archive.namelist())
        (factory.folder("double") / "double-v1.zip").write_bytes(b"changed")
        self.request(url, status=400)

    def test_run_controls_require_current_version_and_cannot_dispatch(self):
        self.request("/api/new", self.brief)

        def state():
            data = self.request("/api/workspace")
            self.assertIn("architect", data["roles"])
            return data["projects"][0]

        before = state()
        initialize = dict(id="double", version=before["version"], action="init")
        self.request("/api/run", initialize, 403, {"X-Factory-Token": ""})
        self.request("/api/run", dict(initialize, settings={"minutes": 0}), 400)
        self.request("/api/run", initialize)
        active = state()
        self.assertEqual(active["run"]["state"], "active")
        self.assertEqual(active["run"]["used"], 0)
        self.request("/api/run", dict(initialize, action="pause"), 400)
        self.request("/api/run", dict(initialize, version=active["version"], action="dispatch"), 400)
        self.request("/api/run", dict(initialize, version=active["version"], action="pause"))
        paused = state()
        self.assertEqual(paused["run"]["state"], "paused")
        self.request("/api/run", dict(initialize, version=paused["version"], action="resume",
                                       settings={"parallel": 1}))
        resumed = state()
        self.assertEqual(resumed["run"]["settings"]["parallel"], 1)
        self.assertEqual(resumed["run"]["used"], 0)
