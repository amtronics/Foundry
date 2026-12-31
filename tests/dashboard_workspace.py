"""Disposable dashboard fixtures. All project details, timings and API responses are synthetic."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from urllib.parse import urlsplit

import crew
import server
import owner_ui


def when(minutes=0):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(timespec="seconds")


def task(key, title, status, age, **details):
    entry = dict(id=key, title=title, status=status, phase=status.capitalize(), updated=when(age),
                 created=when(age+5), mode="maintain", brief="Keep the existing behavior and add regression coverage.")
    entry.update(details)
    return entry


def repository(key, name, slug, stage, jobs):
    sha="ab25d0bca670719fe744d18d281a79f3f4f95dcb"
    plan=dict(profile="node", runner="vps", detected=["Node.js", "GitHub Actions"], revision=sha,
              manager="", node="24", workflows=1, required=["node24","node-test"], external=[],
              ci=["node-test"], labels={"node24":"Node.js 24","node-test":"Node test runner"},
              warnings=[], blockers=[])
    cfg=dict(slug=slug,base="main",mode="maintain",branch="codex/test-"+key,commit=sha,changes=[],
             check_profile=plan,profile="node")
    return dict(id=key,name=name,template="repository",repository=cfg,stage=stage,version=key+"-1",
                revision="3"*64,updated=jobs[0]["updated"] if jobs else when(120),tasks=jobs,
                events=[],history=[],feedback=[],files=["README.md","main.js"],prompt="Test a disposable feature.",
                plan="",brief="Maintain "+name+".",review="",check=None,run=None,releases=[])


def workspace():
    run=crew.make_run(crew.settings({}))
    run.update(id="sample-run",used=3)
    for i,item in enumerate(run["tasks"]):
        phase="done" if i==0 else "claimed" if i<3 else "waiting"
        item.update(state=phase, attempts=int(i<3), owner=(item["role"]+"-team") if i<3 else "",
                    expires=when(-15) if phase=="claimed" else None, note="Scope agreed." if phase=="done" else "")
    checks=[dict(name=name,status="passed",summary=note) for name,note in (
        ("Automated tests","17 tests passed"),("Node.js 24",""),("Node test runner",""))]
    agents=[dict(name=name,status=status,summary=text) for name,status,text in (
        ("Plan","passed","Agreed on the layout and validation rules."),
        ("Implementation","running","Updating the account editor."),("Test coverage","running",""),
        ("Code review","pending",""),("Security review","pending",""))]
    active=task("editing","Group balances by account type","running",0.4,run=run["id"],agents=agents,
                branch="codex/account-editor",phase="Implementation",
                brief="Group related accounts in the editor. Keep totals visible while scrolling and let me add a new account directly to each group.")
    ledger=repository("personal-finance","Personal Finance","amtronics/sample_ledger","building",[
        active,
        task("follow","Check the monthly reminder flow","queued",2,mode="verify"),
        task("failed","Improve the mobile chart layout","blocked",41,summary="A dependency changed since the last check. Review the pinned version before retrying."),
        task("verification","Check the account settings","passed",107,mode="verify",count=17,checks=checks,summary="All 17 tests passed."),
        task("old","Update account labels","cancelled",300),
        task("baseline","Initial repository verification","passed",790,mode="verify",count=17,checks=checks)])
    ledger["run"]=run
    web=repository("amintronics","Amintronics","amtronics/amintronics.uk","review",[
        task("portfolio","Refresh the portfolio homepage","review",8,mode="extend",run="site-review",
             brief="Prioritize featured work and keep the contact link visible on mobile.",
             summary="The homepage is ready for review. All local links and assets passed verification.",
             count=11, checks=checks[1:],pr_url="https://github.com/amtronics/amintronics.uk/pull/7",
             branch="codex/site-review"),
        task("baseline","Initial website verification","passed",870,mode="verify",count=11)])
    site_run=crew.make_run(crew.settings({}))
    site_run.update(id="site-review",state="review",used=6)
    for item in site_run["tasks"]:item.update(state="done",attempts=1)
    web["repository"]["branch"]="codex/site-review"
    web["repository"]["changes"]=[{"path":"main.js","status":"modified"}]
    web.update(check=dict(passed=True,count=11,log="11 tests passed",steps=checks[1:],skipped=[],revision=web["revision"]),
               run=site_run,review="All required checks passed.",pull_request=dict(state="open",number=7,draft=True,
               branch="codex/site-review",run=site_run["id"],revision=web["revision"],url=web["tasks"][0]["pr_url"]))
    game=repository("hokm","Hokm","amtronics/Hokm","completed",[
        task("games","Apply language settings across every game","completed",245,count=192,summary="192 checks passed."),
        task("verified","Initial verification","passed",1190,mode="verify",count=186)])
    demo=dict(id="foundry-dashboard",name="Foundry dashboard",template="web",version="dashboard-1",revision="5"*64,
              stage="queued",updated=when(18),tasks=[task("dashboard-task","Polish dashboard navigation","queued",18)],
              brief="Improve the project workflow.",events=[],files=["index.html","app.js"],check=None,history=[],
              feedback=[],releases=[],plan="",prompt="Coordinate this change.",run=None,review="")
    archive=repository("utilities","Utilities","example/utilities","idle",
                      [task("initial","Initial repository verification","passed",380,count=42,mode="verify",
                            summary="42 tests passed. No files changed.",verified_snapshot="3"*64)])
    voice=dict(slug="amtronics/VoiceOS",base="main",revision="b"*40,profile=None,tasks=[
        task("voice-retry","Verify the booking flow","failed",27,mode="verify",
             summary="One integration check failed. Inspect the result before retrying.",
             checks=[dict(name="Booking confirmation",status="failed",summary="The expected time was missing.")]),
        task("voice-passed","Improve reminders","passed",830,count=65)])
    return dict(projects=[ledger,web,demo,game,archive],voiceos=voice,imports=[],token="test-session",
                worker=dict(status="VPS · Running · project tasks",checked=when(.3)),cloud={"checked":when(.4),"recent":[]},
                root="/workspace/factory",roles=crew.ROLES,defaults=crew.DEFAULTS)


class Dashboard:
    """Exercise the shipped files at the hosted origin without sending any browser requests outside this test."""
    origin = "https://foundry.amintronics.uk"
    def __init__(self, page, ui=None):
        self.page = page
        self.ui = Path(ui) if ui else server.f.ROOT/"ui"
        self.data = workspace()
        self.writes = []
        self.errors = []
        self.external = []
        self.login = False
        self.page.set_default_timeout(5500)
        self.page.on("pageerror",lambda err:self.errors.append(str(err)))
        self.page.route("**/*",self.serve)

    def serve(self, route):
        req = route.request
        if not req.url.startswith(self.origin + "/"):
            self.external.append(req.url)
            return route.abort()
        path = urlsplit(req.url).path
        if req.method=="POST":
            body = req.post_data_json
            self.writes.append((path,body))
            if req.headers.get("x-factory-token") != self.data["token"]:
                return route.fulfill(status=403,json={"error":"Missing token"})
            if path in ("/api/tasks/new","/api/tasks/cancel"):
                p = next(p for p in self.data["projects"] if p["id"]==body["project"])
                if path.endswith("/new"):
                    p["tasks"].insert(0,task("added-task",body["title"],"queued",0,mode=body["mode"],brief=body["brief"]))
                    return route.fulfill(json={"id":"added-task"})
                row = next(t for t in p["tasks"] if t["id"]==body["id"])
                row.update(status="cancelled",phase="Cancelled",updated=when())
                return route.fulfill(json={"id":row["id"]})
            return route.fulfill(status=400,json={"error":"Unsupported action in the disposable workspace."})
        if path=="/api/workspace":
            return route.fulfill(json=self.data)
        if path.startswith("/source/") or path.startswith("/api/diff/"):
            key=path.split("/")[2] if path.startswith("/source/") else path.split("/")[-1]
            return route.fulfill(json=dict(text="Synthetic source",revision=next(p["revision"] for p in self.data["projects"] if p["id"]==key)))
        headers={"Content-Security-Policy":server.CSP,"Cache-Control":"no-store"}
        if self.login and path in ("/","/account/password"):
            return route.fulfill(body=owner_ui.page("login" if path=="/" else "settings",enabled=True),
                                 headers=headers,content_type="text/html;charset=UTF-8")
        file={"":"index.html","login-logo.svg":"logo.svg"}.get(path.lstrip("/"),path.lstrip("/"))
        if file not in {*server.UI,"login.css"}:
            return route.fulfill(status=404,body="Unavailable")
        content=self.ui/file
        if not content.is_file():content=server.f.ROOT/"ui"/file
        mime={".html":"text/html;charset=UTF-8",".js":"application/javascript;charset=UTF-8",
              ".css":"text/css;charset=UTF-8",".svg":"image/svg+xml"}[content.suffix]
        return route.fulfill(body=content.read_bytes(),content_type=mime,headers=headers)

    def open(self, path="overview"):
        if path in ("login","settings"):
            self.login=True
            self.page.goto(self.origin + ("/" if path=="login" else "/account/password"))
            self.page.locator("main h1").wait_for()
            return
        if self.login:
            self.login=False
            self.page.goto("about:blank")
        self.page.goto(self.origin + "/#" + path)
        self.page.wait_for_function("document.querySelector('#navigation a') && document.querySelector('main h1')")
        self.page.evaluate("() => new Promise(r => requestAnimationFrame(()=>requestAnimationFrame(()=>r())))")

    def refresh(self):
        self.page.evaluate("() => refresh(true)")
