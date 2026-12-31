"""Exercise planner responses with real disposable queue state and no model calls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cloud_queue
import crew
import factory as f
import templates_worker as worker
from test_templates_worker import simulated_verification


def multi():
    return {"contract": "Share the navigation state with the UI.",
            "changes": [{"summary": "Track sections", "paths": ["main.py"]},
                        {"summary": "Document Back", "paths": ["README.md"]}]}


class PlanHandoffs(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(f, "ROOT", root))
        self.enterContext(patch.object(f, "PROJECTS", root / "projects"))
        self.enterContext(patch.object(f, "run_tests", simulated_verification))
        self.prompts = []

    def attempt(self, response, brief="Fix Back and add regression tests."):
        if not self.prompts:
            f.create("nav", "python", brief)
        def answer(_, prompt, writable):
            self.assertFalse(writable)
            self.prompts.append(prompt)
            return response
        self.assertTrue(worker.tick(answer, lambda: True))
        self.assertIsNone(cloud_queue.read()["current"])
        return f.load("nav")

    def test_planner_accepts_the_original_contract_without_a_wrapper(self):
        p = self.attempt(json.dumps(multi()))
        self.assertEqual(p["plan"], multi()["contract"])
        self.assertEqual(p["run"]["used"], 1)
        self.assertEqual([t["change"] for t in p["run"]["tasks"] if t.get("change")], multi()["changes"])
        self.assertNotIn("return only JSON", self.prompts[0])
        self.assertIn('"decision":"pass","note":{"contract"', self.prompts[0])
        self.assertIn("QA", self.prompts[0])

    def test_fenced_envelope_and_structured_note_preserve_declared_order(self):
        answer = json.dumps({"decision": "pass", "note": multi()})
        p = self.attempt("  " + chr(96)*3 + "json\n" + answer + "\n" + chr(96)*3 + "\n",
                         "Navigation\n- Track sections\n- Document Back")
        self.assertEqual(p["plan"], multi()["contract"])
        self.assertEqual([t["change"] for t in p["run"]["tasks"] if t.get("change")], multi()["changes"])

    def test_rejected_path_informs_next_attempt_without_echoing_the_reply(self):
        plan = multi()
        plan["changes"][1]["paths"] = ["test_hidden_value.py"]
        p = self.attempt(json.dumps({"decision": "pass", "note": plan}))
        self.assertEqual(p["plan"], "")
        self.assertFalse(any(t.get("change") for t in p["run"]["tasks"]))
        reason = p["run"]["tasks"][0]["note"]
        self.assertIn("Invalid change path", reason)
        self.assertNotIn("hidden_value", json.dumps(p["run"]))
        p = self.attempt('{"decision":"pass","note":"Implement navigation. QA covers Back."}')
        self.assertIn("Invalid change path", self.prompts[-1])
        self.assertNotIn("hidden_value", self.prompts[-1])
        self.assertEqual(p["run"]["tasks"][0]["state"], "done")
        self.assertEqual(p["run"]["used"], 2)
        self.assertEqual(crew.task_for(p["run"], "tests")["state"], "ready")

    def test_dropped_change_does_not_reduce_the_worklist(self):
        plan = multi()
        plan["changes"].pop()
        p = self.attempt(json.dumps(plan), "- Track sections\n- Document Back")
        self.assertIn("original order", p["run"]["tasks"][0]["note"])
        self.assertEqual(len([t for t in p["run"]["tasks"] if t.get("change")]), 2)
        self.assertEqual(p["plan"], "")

    def test_failures_have_distinct_safe_diagnostics_and_limits_still_apply(self):
        p = self.attempt("malformed private value")
        self.assertIn("valid JSON", p["run"]["tasks"][0]["note"])
        p = self.attempt('{"decision":"pass","note":"a","note":"b"}')
        self.assertIn("Duplicate", p["run"]["tasks"][0]["note"])
        p = self.attempt(json.dumps({"decision": "pass", "note": "a"*6100}))
        self.assertEqual(p["run"]["state"], "blocked")
        self.assertIn("6000", p["run"]["reason"])
        self.assertNotIn("private value", json.dumps(p["run"]))
        self.assertEqual(p["run"]["used"], 3)
        self.assertFalse(p["plan"])

    def test_only_plans_allow_the_direct_contract_and_no_other_fields(self):
        for job in ("build", "tests", "review", "security"):
            with self.subTest(job=job), self.assertRaises(ValueError):
                worker._parse({"id": job}, json.dumps(multi()))
        for invalid in (multi() | {"budget": 60}, {"decision":"reject","note":"x"},
                        {"decision":"pass","note":multi() | {"extra":True}},
                        {"decision":"fail","note":multi()}, {"decision":["pass"],"note":"x"},
                        {"decision":"pass","note":json.dumps(multi() | {"budget":60})}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                worker._parse({"id":"plan"}, json.dumps(invalid))
        self.assertEqual(worker._parse({"id":"plan"}, '{"decision":"fail","note":"Needs clarification"}'),
                         ("fail", "Needs clarification"))
