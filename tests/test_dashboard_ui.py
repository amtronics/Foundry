"""Real browser navigation, queue actions and live refresh in a disposable workspace."""
from shutil import which
import unittest

from tests.dashboard_workspace import Dashboard, task, when
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright and which("chromium"),"Requires Playwright and Chromium.")
class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = cls.enterClassContext(sync_playwright())
        cls.browser = cls.pw.chromium.launch(executable_path=which("chromium"), headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport=dict(width=1366,height=840),reduced_motion="reduce")
        self.addCleanup(self.page.close)
        self.demo = Dashboard(self.page)
        self.app = self.demo.data
        self.first = self.app["projects"][0]
        self.q = self.page.locator

    def tearDown(self):
        self.assertEqual(self.demo.errors, [])
        self.assertEqual(self.demo.external, [])

    def no_overflow(self):
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth - innerWidth"),1)
        for modal in self.q("dialog[open]").all():
            self.assertLessEqual(modal.evaluate("d=>d.scrollWidth - d.clientWidth"),1)

    def updated(self):
        self.first["version"] += "x"
        self.first["updated"] = when()
        self.demo.refresh()

    def test_activity_counts_drill_down_to_current_projects_only(self):
        for state,n in [("all",6),("work",2),("attention",1),("review",1)]:
            with self.subTest(state=state):
                self.demo.open()
                button=self.q(f".metrics [data-filter={state}]")
                self.assertEqual(button.locator("b").inner_text(),str(n))
                button.click()
                self.page.wait_for_url("**/#projects")
                self.q(f".filters [data-filter={state}][aria-pressed=true]").wait_for()
                self.assertEqual(self.q("#project-results [data-open]").count(),n)
        self.q(".filters [data-filter=completed]").click()
        self.assertEqual(self.q("#project-results [data-open]").count(),1)
        self.q('#project-results [data-open="hokm"]').wait_for()
        self.assertFalse(self.demo.writes)

    def test_dashboard_links_open_correct_task_and_protected_pr(self):
        self.demo.open()
        self.q('.work-row[href="#project/amintronics/portfolio"]').click()
        self.q("#task-detail").get_by_text("Refresh the portfolio homepage",exact=True).first.wait_for()
        url="https://github.com/amtronics/amintronics.uk/pull/7/files"
        self.assertEqual(self.q('#task-detail a[href*="/pull/"]').first.get_attribute("href"),url)
        self.q("[data-details]").first.click()
        self.q("dialog.detail").wait_for()
        self.assertEqual(self.q('dialog a[href*="/pull/"]').first.get_attribute("href"),url)
        self.page.keyboard.press("Escape")
        self.demo.open("voiceos/voice-retry")
        self.q("#task-detail [data-task-retry]").wait_for()
        self.q("#task-detail").get_by_text("Verify the booking flow",exact=True).first.wait_for()
        self.assertFalse(self.demo.writes)

    def test_foundry_starts_on_main_and_only_revises_a_draft(self):
        project=self.app["projects"][1]
        self.app["projects"].pop(2)
        project.update(id="foundry-dashboard",name="Foundry")
        project["repository"].update(slug="amtronics/Foundry",profile="foundry",by_commit=True)
        project["pull_request"]["url"]="https://github.com/amtronics/Foundry/pull/7"
        self.demo.open("project/foundry-dashboard")
        self.q("[data-details]").first.click()
        self.q("dialog [data-revise]").wait_for()
        self.page.keyboard.press("Escape")
        project.update(pull_request=None,run=None,stage="idle",check=None,tasks=[],version="new-pin")
        self.demo.refresh()
        self.q("[data-details]").first.click()
        self.q("dialog.detail").wait_for()
        self.assertEqual(self.q("dialog [data-revise]").count(),0)
        self.page.keyboard.press("Escape")
        self.q("[data-task-new]").first.click()
        self.assertIn("GitHub main in an isolated worktree",self.q("#task-help").inner_text())
        self.assertIn("draft pull request",self.q("#task-help").inner_text())
        self.q('#project-task-form [value=verify]').check()
        self.assertIn("without opening a pull request",self.q("#task-help").inner_text())
        self.assertFalse(self.demo.writes)

    def test_project_search_focus_and_filter_survive_poll(self):
        self.demo.open("projects")
        field=self.q("[data-project-search]")
        field.fill("amtronics/")
        field.press("End")
        field.press("ArrowLeft")
        self.updated()
        self.assertEqual(field.input_value(),"amtronics/")
        self.assertEqual(field.evaluate("x=>[x===document.activeElement,x.selectionStart]"),[True,9])
        self.assertEqual(self.q("#project-results [data-open]").count(),4)
        field.fill("")
        field.press("/")
        self.assertEqual(field.input_value(),"/")
        self.assertFalse(self.q("dialog").is_visible())
        field.fill("finance")
        self.q("#project-results [data-open]").click()
        self.page.wait_for_url("**/#project/personal-finance")

    def test_keyboard_search_and_untrusted_text(self):
        self.first["tasks"][0]["title"]='Group balances <img src=x onerror="window.bad=1">'
        self.demo.open()
        self.page.keyboard.press("Control+k")
        self.q("#query").fill("group balances")
        self.assertEqual(self.q("#results img").count(),0)
        self.q("#query").press("ArrowDown")
        self.page.keyboard.press("Enter")
        self.page.wait_for_url("**/#project/personal-finance/editing")
        self.q("#task-detail").get_by_text("Group balances <img",exact=False).first.wait_for()
        self.assertFalse(self.page.evaluate("!!window.bad"))
        self.assertFalse(self.demo.writes)

    def test_poll_keeps_task_brief_and_queue_submission_is_single(self):
        self.demo.open("project/personal-finance")
        self.q("[data-task-new]").first.click()
        form=self.q("#project-task-form")
        form.locator('[name=title]').fill("Improve chart labels")
        form.locator("textarea").fill("Keep the browser draft.")
        form.locator("textarea").press("/")
        self.updated()
        self.assertEqual(form.locator("textarea").input_value(),"Keep the browser draft./")
        self.assertEqual(self.q("dialog #query").count(),0)
        self.assertTrue(form.locator("textarea").evaluate("t=>t===document.activeElement"))
        form.locator("button.primary").click()
        self.page.wait_for_url("**/#project/personal-finance/added-task")
        self.assertEqual([r[0] for r in self.demo.writes],["/api/tasks/new"])
        _,payload=self.demo.writes[0]
        self.assertEqual(payload["project"],"personal-finance")
        self.assertEqual(payload["brief"],"Keep the browser draft./")
        self.assertTrue(payload["request_id"])
        self.q("#task-detail [data-task-cancel]").click()
        self.q("#cancel-task button.primary").click()
        self.q("#task-detail [data-task-retry]").wait_for()
        self.assertEqual(self.demo.writes[1],("/api/tasks/cancel",{"project":"personal-finance","id":"added-task"}))
        self.q("#task-detail [data-task-retry]").click()
        self.assertEqual(form.locator("textarea").input_value(),"Keep the browser draft./")
        self.assertEqual(len(self.demo.writes),2)

    def test_phone_queue_history_detail_and_back(self):
        self.page.set_viewport_size(dict(width=375,height=740))
        self.demo.open("project/personal-finance")
        history=self.q('[data-list=history]')
        self.q("[data-history-search]").fill("account")
        self.q("[data-history-filter]").select_option("passed")
        self.updated()
        self.assertEqual(self.q("[data-history-search]").input_value(),"account")
        self.assertEqual(self.q("[data-history-filter]").input_value(),"passed")
        self.assertEqual(history.locator("a").count(),1)
        self.assertEqual(self.q('[data-list=queue] a').count(),2)
        history.locator("a").click()
        self.page.wait_for_url("**/#project/personal-finance/verification")
        self.q("#task-detail").wait_for()
        self.assertFalse(history.is_visible())
        self.no_overflow()
        self.q(".task-back").first.click()
        history.wait_for()
        self.assertEqual(self.q("[data-history-search]").input_value(),"account")
        self.assertFalse(self.q("#task-detail").is_visible())
        self.assertFalse(self.demo.writes)

    def test_mobile_navigation_offline_and_source_only(self):
        self.page.set_viewport_size(dict(width=320,height=740))
        self.first["repository"].update(profile="unconfigured",check_profile={"blockers":["Needs an offline runner."]})
        self.first["tasks"]=[]
        self.first["run"]=None
        self.first["stage"]="idle"
        self.demo.open()
        menu=self.q("#menu")
        menu.click()
        self.assertEqual(menu.get_attribute("aria-expanded"),"true")
        self.page.keyboard.press("Escape")
        self.assertEqual(menu.get_attribute("aria-expanded"),"false")
        menu.click()
        self.q('#navigation a[href="#projects"]').click()
        self.page.wait_for_url("**/#projects")
        self.assertEqual(menu.get_attribute("aria-expanded"),"false")
        self.q('[data-open="personal-finance"]').first.click()
        self.page.get_by_text("Browse source",exact=True).wait_for()
        self.assertEqual(self.q("[data-task-new]").count(),0)
        self.page.evaluate("window.dispatchEvent(new Event('offline'))")
        self.q("#workspace > .reconnect").wait_for()
        self.no_overflow()
        self.demo.refresh()
        self.q("#workspace > .reconnect").wait_for(state="hidden")
        self.assertFalse(self.demo.writes)

    def test_empty_workspace_still_allows_first_project(self):
        self.app.update(projects=[],voiceos={},imports=[])
        self.demo.open()
        self.q('[data-new=""]').first.click()
        self.q("#import-project input[name=url]").wait_for()
        self.assertFalse(self.demo.writes)

    def test_keyboard_quick_task_routes_to_the_chosen_project_only(self):
        other = self.app["projects"][-1]
        other["repository"].update(profile="unconfigured",check_profile={"blockers":["Unavailable."]})
        self.demo.open()
        self.q("[data-quick-task]").click()
        field = self.q("#query")
        field.fill(other["name"])
        self.assertEqual(self.q("#results [role=option]").count(),0)
        field.press("Enter")
        self.assertTrue(field.is_visible())
        field.fill("sample_ledger")
        self.assertEqual(self.q("#results [role=option]").count(),1)
        field.press("Enter")
        form = self.q("#project-task-form")
        form.wait_for()
        self.assertEqual(form.get_attribute("data-project"),self.first["id"])
        form.locator("[name=title]").fill("Confirm categories")
        form.locator("textarea").fill("Reconcile the monthly totals.")
        self.updated()
        form.locator("button.primary").click()
        self.page.wait_for_url("**/#project/personal-finance/added-task")
        self.assertEqual(len(self.demo.writes),1)
        route,body = self.demo.writes[0]
        self.assertEqual((route,body["project"],body["title"]),
                         ("/api/tasks/new",self.first["id"],"Confirm categories"))

    def test_skip_link_search_escape_and_drawer_restore_keyboard_focus(self):
        self.page.set_viewport_size(dict(width=390,height=844))
        self.demo.open("projects")
        self.q("#skip-main").focus()
        self.page.keyboard.press("Enter")
        self.assertEqual(self.page.evaluate("document.activeElement.id"),"main")
        self.assertTrue(self.page.url.endswith("#projects"))
        self.page.keyboard.press("/")
        self.q("#query").wait_for()
        self.page.keyboard.press("Escape")
        self.q("dialog").wait_for(state="hidden")
        self.q("#menu").click()
        self.assertTrue(self.page.evaluate("document.querySelector('#side').contains(document.activeElement)"))
        self.page.keyboard.press("Escape")
        self.assertEqual(self.page.evaluate("document.activeElement.id"),"menu")
        self.page.set_viewport_size(dict(width=1280,height=870))
        self.page.wait_for_function("!document.querySelector('#side').inert")
        self.assertTrue(self.q("#navigation [aria-current]").is_visible())
        self.q("#menu").click()
        self.assertTrue(self.q("#side").evaluate("s=>s.inert"))
        self.assertFalse(self.q("#workspace").evaluate("s=>s.inert"))
        self.no_overflow()
        self.assertFalse(self.demo.writes)

    def test_history_offsets_and_filtered_selections_survive_fresh_data(self):
        self.first["tasks"].extend(task("audit-"+str(i),"Reconcile totals "+str(i),"passed",500+i)
                                   for i in range(25))
        self.demo.open("project/personal-finance")
        self.q("[data-history-search]").fill("reconcile")
        self.q("[data-history-filter]").select_option("passed")
        history=self.q("[data-list=history]")
        self.assertEqual(history.locator("a").count(),25)
        row=history.locator('a[href$="/audit-17"]')
        row.focus()
        row.evaluate("el=>el.scrollIntoView({block:'center'})")
        before=history.evaluate("el=>[el.scrollTop,scrollY]")
        self.assertGreater(sum(before),0)
        self.updated()
        self.assertEqual(history.evaluate("el=>[el.scrollTop,scrollY]"),before)
        self.assertTrue(row.evaluate("el=>document.activeElement===el"))
        self.assertFalse(self.demo.writes)

    def test_live_task_moves_to_history_without_stale_controls(self):
        self.demo.open("project/personal-finance/editing")
        self.q("#task-detail [data-action=pause]").wait_for()
        self.q("#task-detail details[data-disclosure]").first.locator("summary").click()
        self.first["tasks"][0].update(status="passed",phase="Verification",count=18,summary="All 18 tests passed.",
                                      checks=[dict(name="Interactive checks",status="passed",summary="18 tests passed"),
                                              dict(name="External check",status="skipped",summary="Separate check")])
        for agent in self.first["tasks"][0]["agents"]:
            agent["status"]="passed"
        self.first["run"]["state"]="review"
        self.updated()
        self.q('[data-list=history] a[href$="/editing"]').wait_for()
        self.assertEqual(self.q('[data-list=queue] a').count(),1)
        self.assertEqual(self.q("#task-detail [data-action=pause],#task-detail [data-action=resume]").count(),0)
        self.assertEqual(self.q("#task-detail .task-summary").count(),0)
        self.assertTrue(self.q("#task-detail details[data-disclosure]").first.evaluate("d=>d.open"))
        label=self.q("#task-detail .task-progress label").inner_text()
        self.assertIn("1 check skipped",label)
        self.assertIn("18 tests passed",label)
        self.demo.open("project/personal-finance/missing")
        self.q("#task-detail").get_by_text("Task unavailable").wait_for()
        self.assertEqual(self.q("#task-detail button").count(),0)
        self.assertFalse(self.demo.writes)

    def test_review_links_disappear_if_the_reviewed_source_has_changed(self):
        site=self.app["projects"][1]
        self.demo.open("project/amintronics/portfolio")
        self.q('[data-details]').first.click()
        self.q('dialog a[href*="/pull/"]').first.wait_for()
        site.update(stage="changed",revision="9"*64,version="changed-source")
        self.demo.refresh()
        self.assertTrue(self.q("dialog.detail").is_visible())
        self.assertEqual(self.q('dialog a[href*="/pull/"], #task-detail a[href*="/pull/"]').count(),0)
        self.assertEqual(self.q("dialog [data-approve]").count(),0)
        self.assertFalse(self.demo.writes)

    def test_switch_modes_keeps_the_edited_text_and_escape_writes_nothing(self):
        self.demo.open("project/personal-finance")
        self.q("[data-task-new]").first.click()
        form=self.q("#project-task-form")
        title,brief=form.locator("[name=title]"),form.locator("textarea")
        self.assertTrue(title.evaluate("e=>e===document.activeElement"))
        form.locator("[name=mode][value=verify]").locator("..").click()
        self.assertTrue(title.input_value() and brief.input_value())
        title.fill("Confirm keyboard shortcuts")
        brief.fill("Exercise shortcuts during a refresh.")
        for mode in ["extend","maintain","verify"]:
            form.locator('[name=mode][value='+mode+']').locator("..").click()
            self.assertEqual(title.input_value(),"Confirm keyboard shortcuts")
            self.assertEqual(brief.input_value(),"Exercise shortcuts during a refresh.")
        self.page.keyboard.press("Escape")
        self.assertFalse(self.demo.writes)

    def test_no_horizontal_page_scroll_and_no_clipped_dialog(self):
        self.first["tasks"].extend(task("extra-"+str(i), "Audit "+str(i), "passed",450+i) for i in range(21))
        self.first["name"]="An unbroken "+("X"*60)
        self.first["tasks"][0]["title"]="T"*100
        self.first["tasks"][0]["brief"]="https://example.invalid/"+"x"*350
        for width in (320,390,768,1024,1440):
            self.page.set_viewport_size(dict(width=width,height=800))
            for path in ("overview","projects","project/personal-finance","project/personal-finance/editing",
                         "orchestration/personal-finance","activity","releases","templates","guide"):
                with self.subTest(width=width,path=path):
                    self.demo.open(path)
                    self.no_overflow()
            self.demo.open("project/personal-finance")
            self.q("[data-task-new]").first.click()
            self.no_overflow()
            self.page.keyboard.press("Escape")
        self.assertFalse(self.demo.writes)
