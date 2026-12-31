"""Single-user dashboard. The HTTP interface cannot invoke Codex or run tests."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import mimetypes
import secrets
import threading
from urllib.parse import unquote, urlsplit

import factory as f
import crew
import cloud_queue
import voiceos
import project_tasks
import project_imports

TOKEN = secrets.token_urlsafe(32)
UI = {"index.html", "style.css", "app.js", "factory.svg", "logo.svg"}
CSP = ("default-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'self'")
PREVIEW = ("sandbox allow-scripts allow-modals allow-forms; default-src 'none'; script-src 'self' 'unsafe-inline'; "
           "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; "
           "base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


class Handler(BaseHTTPRequestHandler):
    def send(self, data, mime, status=200, *, download=None, preview=False):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", PREVIEW if preview else CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()
        self.wfile.write(data)

    def reply(self, obj, status=200):
        self.send(json.dumps(obj).encode(), "application/json; charset=utf-8", status)

    def do_GET(self):
        try:
            path = unquote(urlsplit(self.path).path).lstrip("/") or "index.html"
            if path in UI:
                self.send((f.ROOT / "ui" / path).read_bytes(), mimetypes.guess_type(path)[0])
                return
            with f.locked():
                if path == "api/workspace":
                    projects = f.listing()
                    for p in projects:
                        p["prompt"] = f.prompt(p["id"])
                        p["tasks"] = project_tasks.board(p)
                        p.pop("requests", None)
                        p.pop("task_history", None)
                    self.reply(dict(projects=projects, imports=project_imports.rows(), token=TOKEN, root=str(f.ROOT),
                                    roles=crew.ROLES, defaults=crew.DEFAULTS, cloud=cloud_queue.read(),
                                    worker=voiceos.worker_status(),
                                    voiceos=voiceos.workspace()))
                    return
                if path.startswith("api/task-diff/"):
                    key, task_id = path[len("api/task-diff/"):].split("/", 1)
                    return self.reply(project_tasks.saved_diff(f.load(key), task_id))
                if path.startswith("api/diff/"):
                    import repo_handoff
                    p = f.load(path[len("api/diff/"):])
                    if p["template"] != "repository":
                        raise f.Problem("Expected a repository.")
                    files = f.snapshot(p["id"])
                    patch = repo_handoff.diff(p, files)
                    if len(patch) > 1_000_000:
                        raise f.Problem("Large diff. Inspect the local worktree with Codex.")
                    self.reply(dict(text=patch, revision=f.digest(files)))
                    return
                parts = path.split("/", 2)
                if len(parts) != 3:
                    self.reply({"error": "Not found"}, 404)
                    return
                kind, key, name = parts
                p = f.load(key)
                if kind == "download" and "/" not in name:
                    release = next((r for r in p["releases"] if r["name"] == name), None)
                    if release:
                        file = f.folder(key) / name
                        if file.is_symlink() or not file.is_file():
                            raise f.Problem("Archive missing.")
                        data = file.read_bytes()
                        if hashlib.sha256(data).hexdigest() != release["sha256"]:
                            raise f.Problem("Archive has changed.")
                        self.send(data, "application/zip", download=name)
                        return
                elif kind == "source":
                    files = f.snapshot(key)
                    if name in files:
                        data = files[name]
                        if len(data) > 200000 or b"\0" in data:
                            raise f.Problem("Open this binary or large file from the workspace.")
                        self.reply({"text": data.decode(errors="replace"), "revision": f.digest(files)})
                        return
                elif kind == "preview" and p["template"] == "web" and p["stage"] in ("review", "released"):
                    files = f.snapshot(key)
                    if name in files and f.digest(files) == p["check"]["revision"]:
                        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                        self.send(files[name], mime, preview=True)
                        return
                self.reply({"error": "File not available."}, 404)
        except (f.Problem, OSError, ValueError) as error:
            self.reply({"error": str(error)}, 400)

    def do_POST(self):
        try:
            supplied = self.headers.get("X-Factory-Token", "")
            if (self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
                    or self.headers.get_content_type() != "application/json"
                    or not supplied or not supplied.isascii()):
                self.reply({"error": "Invalid dashboard request."}, 403)
                return
            if not secrets.compare_digest(supplied, TOKEN):
                # The UI can re-read the process token and retry only this pre-mutation failure.
                self.reply({"code": "stale_token", "error": "Refresh this workspace and retry."}, 403)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 50000:
                raise f.Problem("Invalid request length.")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise f.Problem("Invalid request.")
            with f.locked():
                if self.path == "/api/import":
                    return self.reply(project_imports.enqueue(body))
                if self.path == "/api/import/dismiss":
                    return self.reply(project_imports.dismiss(body))
                if self.path in ("/api/tasks/new", "/api/tasks/cancel"):
                    return self.reply(project_tasks.change(body, cancel=self.path.endswith("/cancel")))
                if self.path == "/api/voiceos/new":
                    return self.reply(voiceos.create(body))
                if self.path == "/api/voiceos/cancel":
                    return self.reply(voiceos.cancel(body))
                if self.path == "/api/new":
                    p = f.create(body["name"], body["template"], body["brief"])
                elif self.path == "/api/run":
                    p = f.load(body["id"])
                    if f.status(p)["version"] != body["version"]:
                        raise f.Problem("Project changed. Refresh and try again.")
                    p = crew.control(p, body["action"], body.get("settings"))
                elif self.path == "/api/revise":
                    p = f.load(body["id"])
                    if f.status(p)["version"] != body["version"]:
                        raise f.Problem("Project has changed. Refresh first.")
                    p = f.revise(body["id"], body["note"])
                elif self.path == "/api/approve":
                    p = f.approve(body["id"], body["version"])
                else:
                    self.reply({"error": "Not found."}, 404)
                    return
                self.reply({"id": p["id"]})
        except (ValueError, KeyError, TypeError, OSError) as error:
            self.reply({"error": str(error)}, 400)


def observe_reviews(stop):
    """Keep network I/O out of page loads. The CLI also refreshes when the dashboard sleeps."""
    import pr_status
    while not stop.is_set():
        pr_status.sweep(background=True)
        if stop.wait(60):
            return


def serve_dashboard(host, port):
    with ThreadingHTTPServer((host, port), Handler) as server:
        stop = threading.Event()
        observer = threading.Thread(target=observe_reviews, args=(stop,), daemon=True)
        observer.start()
        print(f"Foundry listening on {host}:{port}", flush=True)
        try:
            server.serve_forever()
        finally:
            stop.set()
