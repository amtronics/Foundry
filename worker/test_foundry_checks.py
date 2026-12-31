"""Exercise fixed app, worker and browser-code gates without a Docker daemon."""
from contextlib import contextmanager
import unittest
from unittest.mock import Mock

import check_profiles as cp
import factory as f
import foundry_checks as gates

PY = b".......\n----------------------------------------------------------------------\nRan 7 tests in 0.123s\n\nOK\n"
NODE = b"# tests 28\n# suites 0\n# pass 28\n# fail 0\n# cancelled 0\n# skipped 0\n# todo 0\n# duration_ms 128\n"


class Checks(unittest.TestCase):
    def test_failures_empty_and_incomplete_results_do_not_pass(self):
        for result in [b"", PY.replace(b"OK", b"FAILED"), PY.replace(b"7 tests",b"0 tests"),
                       PY.replace(b"OK",b"OK (skipped=1)"),PY+b"trailing"]:
            with self.assertRaises(f.Problem):
                gates.result("foundry-core",0,result)
        for key in (b"fail",b"cancelled",b"skipped",b"todo"):
            with self.assertRaises(f.Problem):
                gates.result("foundry-ui",0,NODE.replace(key+b" 0",key+b" 1"))
        with self.assertRaises(f.Problem):
            gates.result("foundry-ui",1,NODE)

    def test_evidence_is_bound_to_the_exact_snapshot_and_no_arbitrary_commands(self):
        commands = []
        @contextmanager
        def box(args,timeout):
            commands.append(args)
            self.assertNotIn("untrusted-script",str(args))
            self.assertNotIn("-v",args)
            child = Mock(returncode=0)
            child.communicate.return_value=(NODE if "node-image" in args else PY,None)
            yield child
            self.assertIsInstance(child.communicate.call_args.args[0],bytes)
        files = {"app.py":b"untrusted-script"}
        result = gates.verify(files,box,"python-image","node-image")
        self.assertEqual(len(commands),3)
        self.assertEqual(result["revision"],f.digest(files))
        self.assertEqual(result["count"],42)
        self.assertFalse(result["skipped"])
        self.assertFalse(cp.missing_steps(dict(required=cp.FOUNDRY_STEPS),result["steps"]))
