"""Exercise the GitHub import UI with a loopback dashboard and a simulated worker."""
from http.server import ThreadingHTTPServer
import json
import secrets
from shutil import which
from threading import Thread
import unittest

import server

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


SLUG = "example/private_app"
URL = "https://github.com/" + SLUG


def row(status, message="", project=""):
    return dict(id="import-1", slug=SLUG, status=status, message=message, project=project)


def project():
    return dict(id="private-app", name="Private App", template="repository", stage="idle",
                events=[], tasks=[], version="1", updated="2026-01-01T00:00:00Z",
                repository=dict(slug=SLUG, base="develop", commit="a"*40, mode="maintain"))


class Dashboard(server.Handler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/api/workspace":
            return self.reply(self.server.workspace)
        if self.path.lstrip("/") in server.UI | {""}:
            return super().do_GET()
        self.reply({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.writes.append((self.path, body))
        if self.headers.get("X-Factory-Token") != self.server.workspace["token"]:
            return self.reply({"error": "Missing workspace token"}, 403)
        if self.path == "/api/import":
            self.server.workspace["imports"] = [self.server.result]
            return self.reply(self.server.result)
        if self.path == "/api/import/dismiss":
            self.server.workspace["imports"] = []
            return self.reply({"id": body["id"]})
        self.reply({}, 404)


@unittest.skipUnless(sync_playwright and which("chromium"), "Requires Playwright and Chromium.")
class ImportBrowserTests(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Dashboard))
        self.http.workspace = dict(token=secrets.token_urlsafe(32), projects=[], imports=[], root="/demo")
        self.http.result = row("queued", "Waiting for a worker")
        self.http.writes = []
        thread = Thread(target=self.http.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.http.shutdown)
        self.url = "http://%s:%s/" % self.http.server_address
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(executable_path=which("chromium"), headless=True)
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.set_default_timeout(5000)

    def open_import(self):
        self.page.goto(self.url + "#projects")
        self.page.locator('[data-new=""]').first.click()
        self.page.locator("#import-project").wait_for()
        return self.page.locator("#import-project [name=url]")

    def poll(self, entry):
        self.http.workspace["imports"] = [entry]
        self.page.evaluate("() => refresh(true)")

    def test_one_private_link_opens_the_board_after_worker_finishes_on_mobile(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 800})
        link = self.open_import()
        self.assertFalse(page.locator("[name=brief]").is_visible())
        link.fill(URL)
        link.press("Enter")
        status = page.locator("#import-status")
        status.filter(has_text="Waiting for a worker").wait_for()
        self.poll(row("running", "Checking the default branch"))
        status.filter(has_text="Checking the default branch").wait_for()
        self.assertTrue(page.locator("dialog").evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
        self.http.workspace["projects"] = [project()]
        self.poll(row("ready", project="private-app"))
        page.wait_for_url(self.url + "#project/private-app")
        page.locator(".task-source").filter(has_text=SLUG).wait_for()
        for name in ("queue", "history"):
            page.locator('[data-list="%s"]' % name).wait_for()
        self.assertFalse(page.locator("dialog").is_visible())
        self.assertEqual(self.http.writes, [("/api/import", {"url": URL})])
        self.assertEqual(page.evaluate("localStorage.length + sessionStorage.length"), 0)

    def test_existing_repository_opens_without_a_second_submission(self):
        self.http.workspace["projects"] = [project()]
        self.http.result = row("ready", project="private-app")
        self.open_import().fill(URL + ".git")
        self.page.locator("#import-submit").click()
        self.page.wait_for_url(self.url + "#project/private-app")
        self.page.locator(".worker-info").wait_for()
        self.assertLessEqual(len(self.http.writes), 1)

    def test_source_only_repository_explains_unavailable_tasks(self):
        item = project()
        blocker = "An offline runner is required for this project."
        item["repository"].update(profile="unconfigured", check_profile={"blockers": [blocker]})
        self.http.workspace["projects"] = [item]
        self.page.goto(self.url + "#project/private-app")
        self.page.get_by_text(blocker, exact=True).wait_for()
        self.page.get_by_text("Browse source", exact=True).wait_for()
        self.assertEqual(self.page.locator("[data-task-new]").count(), 0)
        self.assertEqual(self.http.writes, [])

    def test_invalid_links_never_reach_the_api_and_templates_remain_available(self):
        link = self.open_import()
        with_credentials = URL.replace("github.com", "user:password@github.com")
        for invalid in (with_credentials, "https://github.com.example.org/a/b",
                        "https://github.com/example/repo/tree/main", URL + "?token=secret", "http://github.com/a/b"):
            link.fill(invalid)
            link.press("Enter")
        self.page.locator('[name="source"][value="template"]').locator("..").click()
        self.page.locator("#create [name=name]").wait_for()
        self.assertEqual(set(self.page.locator("#create [name=template]").evaluate_all(
            "items => items.map(item => item.value)")), {"web", "python"})
        self.assertEqual(self.http.writes, [])

    def test_failed_import_survives_reload_can_retry_and_dismiss(self):
        page = self.page
        self.open_import().fill(URL)
        page.locator("#import-submit").click()
        page.locator("#import-status").filter(has_text="Waiting for a worker").wait_for()
        page.keyboard.press("Escape")
        failed = row("failed", "Check repository access")
        self.http.workspace["imports"] = [failed]
        page.reload()
        page.locator("[data-import-retry]").click()
        page.locator("#import-status").filter(has_text="Waiting for a worker").wait_for()
        self.poll(failed)
        page.locator("#import-status").filter(has_text=failed["message"]).wait_for()
        page.keyboard.press("Escape")
        dismiss = page.locator("[data-import-dismiss]")
        dismiss.click()
        dismiss.wait_for(state="hidden")
        self.assertEqual(self.http.writes, [("/api/import", {"url": URL})] * 2 +
                         [("/api/import/dismiss", {"id": failed["id"]})])
