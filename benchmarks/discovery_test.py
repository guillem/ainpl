"""Focused regressions for the discovery harness. Run with python3 -B benchmarks/discovery_test.py."""

import tempfile
import unittest
from pathlib import Path

from adapters import wire
from discovery import envelope
from discovery_project import Fixture, Project, expression, grade


class DiscoveryTests(unittest.TestCase):
    def test_seed_and_independent_growth(self):
        base = Fixture(19, 0, 1, True)
        larger = Fixture(19, 32, 8, True)
        self.assertEqual(base.policies, larger.policies)
        self.assertEqual(base.functions.keys() & larger.functions.keys(), base.functions.keys())
        self.assertEqual(len(larger.functions) - len(base.functions), 32 + 7)
        other = Fixture(41, 0, 1, True)
        self.assertNotEqual(base.policies["wholesale"], other.policies["wholesale"])
        for arm in ("python-text", "python-semantic", "ainpl-text", "ainpl-semantic"):
            prompt = wire(envelope(arm))
            for key in larger.functions:
                self.assertNotIn(key, prompt)
                self.assertNotIn(larger.paths[key], prompt)

    def test_unsafe_python_node_rejected_even_in_unreached_branch(self):
        with self.assertRaises(ValueError):
            expression("0 if 1 else requested.__class__")

    def test_caller_query_uses_current_source(self):
        fixture = Fixture(19, 0, 2, True)
        with tempfile.TemporaryDirectory() as temp:
            project = Project("python-semantic", Path(temp), None, fixture)
            policy = fixture.policies["wholesale"]
            callers = project.apply({"op": "get_callers", "id": policy})
            self.assertEqual(set(callers), set(fixture.channels["wholesale"]))
            project.apply({"op": "replace_implementation", "id": callers[0], "body": "0"})
            self.assertEqual(project.apply({"op": "get_callers", "id": policy}), callers[1:])

    def test_valid_outputs_can_still_fail_impact_and_collateral_checks(self):
        fixture = Fixture(19, 1, 2, True)
        with tempfile.TemporaryDirectory() as temp:
            project = Project("python-semantic", Path(temp), None, fixture)
            project.apply({"op": "replace_implementation", "id": fixture.policies["wholesale"],
                           "body": "min(90, max(0, requested))"})
            noise = next(k for k, path in fixture.paths.items() if path.startswith("reporting/"))
            project.apply({"op": "replace_implementation", "id": noise, "body": "1"})
            result = grade(project, [])
            self.assertEqual(result["passed_values"], result["total_values"])
            self.assertFalse(result["success"])
            self.assertFalse(result["checks"]["collateral_unchanged"])
            self.assertFalse(result["checks"]["direct_callers_reported"])


if __name__ == "__main__":
    unittest.main()
