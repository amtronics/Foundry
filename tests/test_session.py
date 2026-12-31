"""Session recovery tests with a disposable loopback dashboard and simulated preview gateway."""
from http.client import HTTPConnection
from http.server import HTTPServer
import json
from pathlib import Path
import secrets
from shutil import which
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import factory
import server

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


class Preview(server.Handler):
    def do_GET(self):
        if self.path == "/api/workspace" and self.server.blocked:
            self.send(b"<html>Sign in</html>", "text/html; charset=utf-8", self.server.blocked)
            return
        if self.path == "/unexpected":
            self.server.followed = True
            self.reply({})
            return
        super().do_GET()

    def do_POST(self):
        self.server.writes.append(self.path)
        if self.server.failure == "restart":
            with patch.object(server, "TOKEN", secrets.token_urlsafe(32)):
                super().do_POST()
        elif self.server.failure == "redirect":
            self.send_response(307)
            self.send_header("Location", "/unexpected")
            self.end_headers()
        elif self.server.failure:
            self.reply({"error": "Preview denied access"}, self.server.failure)
        else:
            super().do_POST()


class SessionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(dir=factory.ROOT)))
        self.enterContext(patch.object(factory, "PROJECTS", root / "projects"))
        self.enterContext(patch.object(server, "TOKEN", secrets.token_urlsafe(32)))
        self.enterContext(patch.object(Preview, "log_message"))
        self.http = self.enterContext(HTTPServer(("127.0.0.1", 0), Preview))
        self.http.blocked = self.http.failure = self.http.followed = False
        self.http.writes = []
        self.url = "http://%s:%s/" % self.http.server_address
        worker = Thread(target=self.http.serve_forever, args=(0.01,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.http.shutdown)

    def test_only_stale_token_errors_are_retryable_before_writing(self):
        for origin, mime, token, retry in [
            ("same-origin", "application/json", "wrong", True),
            ("same-origin", "application/json", "", False),
            ("cross-site", "application/json", "wrong", False),
            ("same-site", "application/json", server.TOKEN, False),
            ("same-origin", "text/plain", "wrong", False),
        ]:
            conn = HTTPConnection(*self.http.server_address, timeout=5)
            try:
                conn.request("POST", "/api/new", b'{"name":"Demo","template":"web","brief":"Check."}',
                             {"Content-Type": mime, "Sec-Fetch-Site": origin, "X-Factory-Token": token})
                response = conn.getresponse()
                self.assertEqual(response.status, 403)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertNotIn("Set-Cookie", response.headers)
                self.assertEqual(json.loads(response.read()).get("code") == "stale_token", retry)
            finally:
                conn.close()
        self.assertFalse(factory.folder("demo").exists())

    def form(self, width=1200):
        if not sync_playwright or not which("chromium"):
            self.skipTest("Optional browser coverage requires Playwright and Chromium.")
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(executable_path=which("chromium"), headless=True)
        self.addCleanup(browser.close)
        page = browser.new_page(viewport={"width": width, "height": 860})
        page.set_default_timeout(4000)
        page.goto(self.url)
        page.locator("[data-new]").first.click()
        page.locator('[name=source][value=template]').locator("..").click()
        page.locator('[name="name"]').fill("Demo")
        page.locator('[name="brief"]').fill("Keep this unsaved draft.")
        return page

    def test_restart_reloads_token_and_retries_exactly_once(self):
        page = self.form()
        server.TOKEN = secrets.token_urlsafe(32)
        page.locator("#create-next").click()
        page.locator("[data-details]").click()
        page.locator("dialog.detail").wait_for()
        self.assertEqual(self.http.writes, ["/api/new", "/api/new"])
        self.assertEqual(factory.load("demo")["brief"], "Keep this unsaved draft.")
        self.assertEqual(page.evaluate("localStorage.length+sessionStorage.length"), 0)

    def test_rotation_never_changes_the_requested_version(self):
        page = self.form()
        page.locator("#create-next").click()
        page.locator("[data-details]").click()
        page.locator("[data-revise]").click()
        note = page.locator("#revise textarea")
        note.fill("My new request")
        factory.revise("demo", "Saved in another tab")
        server.TOKEN = secrets.token_urlsafe(32)
        page.locator("#revise .primary").click()
        page.locator("#error").filter(has_text="changed").wait_for()
        self.assertEqual(self.http.writes, ["/api/new", "/api/revise", "/api/revise"])
        self.assertEqual(factory.load("demo")["feedback"], ["Saved in another tab"])
        self.assertEqual(note.input_value(), "My new request")

    def test_old_poll_cannot_clear_a_newer_offline_signal(self):
        page = self.form()
        held = []
        page.route("**/api/workspace", lambda route: held.append(route))
        with page.expect_request("**/api/workspace"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.evaluate("window.dispatchEvent(new Event('offline'))")
        with page.expect_response("**/api/workspace"):
            held[0].continue_()
        page.evaluate("() => pendingRefresh")
        self.assertTrue(page.locator("dialog .reconnect").is_visible())
        page.unroute("**/api/workspace")
        page.locator("dialog [data-reconnect]").click()
        page.locator("dialog .reconnect").wait_for(state="hidden")

    def test_second_token_rejection_stops_retrying(self):
        page = self.form()
        server.TOKEN = secrets.token_urlsafe(32)
        self.http.failure = "restart"
        page.locator("#create-next").click()
        page.locator("#error").filter(has_text="restarted").wait_for()
        self.assertEqual(self.http.writes, ["/api/new", "/api/new"])
        self.assertFalse(factory.folder("demo").exists())

    def test_preview_expiry_and_wake_preserve_form_on_mobile(self):
        page = self.form(width=390)
        banner = page.locator("dialog .reconnect")
        for code in (401, 200):
            self.http.blocked = code
            page.evaluate("window.dispatchEvent(new Event('focus'))")
            login = banner.locator("a")
            login.wait_for()
            self.assertEqual(login.get_attribute("href"), "/")
            self.assertEqual(login.get_attribute("target"), "_blank")
            self.assertIn("noopener", login.get_attribute("rel"))
            self.assertEqual(page.locator("#online").text_content(), "Sign-in required")
            self.http.blocked = False
            page.evaluate("window.dispatchEvent(new Event('focus'))")
            banner.wait_for(state="hidden")
            self.assertEqual(page.locator('[name="brief"]').input_value(), "Keep this unsaved draft.")
        page.evaluate("window.dispatchEvent(new Event('offline'))")
        banner.wait_for()
        self.assertFalse(banner.locator("a").is_visible())
        page.evaluate("window.dispatchEvent(new Event('online'))")
        banner.wait_for(state="hidden")
        self.assertFalse(self.http.writes)

    def test_no_post_replay_on_redirect_ambiguous_failure_or_other_forbidden(self):
        page = self.form()
        for index, failure in enumerate(("redirect", 503, 403), 1):
            self.http.failure = failure
            page.locator("#create-next").click()
            page.locator("dialog [data-reconnect]").click()
            page.locator("dialog .reconnect").wait_for(state="hidden")
            self.assertEqual(self.http.writes, ["/api/new"] * index)
            self.assertFalse(self.http.followed)
            self.assertEqual(page.locator('[name="brief"]').input_value(), "Keep this unsaved draft.")
        self.assertFalse(factory.folder("demo").exists())

