"""Focused regressions for the discovery harness. Run with python3 -B benchmarks/discovery_test.py."""

import tempfile
import unittest
from pathlib import Path

from adapters import wire
from discovery import ROOT, checked_reference, envelope, reference
from discovery_project import Fixture, Project, expression, grade


class DiscoveryTests(unittest.TestCase):
    def test_opt_in_menu_only_adds_zero_argument_validate(self):
        for arm in ("ainpl-semantic", "ainpl-text", "python-semantic", "python-text"):
            old = envelope(arm)
            new = envelope(arm, validation_feedback=True)
            self.assertTrue(new["tools"][-2].startswith("validate()"))
            del new["tools"][-2]
            self.assertEqual(old, new)

    def test_invalid_draft_repair_and_private_grade_all_arms(self):
        for arm in ("python-text", "python-semantic", "ainpl-text", "ainpl-semantic"):
            with self.subTest(arm=arm), tempfile.TemporaryDirectory() as temp:
                fixture = Fixture(19, 2, 2, arm.startswith("python"))
                p = Project(arm, Path(temp), ROOT / "target/debug/ainpl", fixture, validation_feedback=True)
                if p.native:
                    base = p.native.call("head")
                    draft = p.native.call("export_program", tx=p.tx)
                    open_drafts = set((Path(temp) / "store/drafts").iterdir())
                self.assertEqual(p.apply({"op": "validate"}), {"valid": True, "diagnostics": []})
                with self.assertRaisesRegex(ValueError, "no arguments"):
                    p.apply({"op": "validate", "id": "x"})
                stages = checked_reference(reference(arm, "wholesale"), arm, inject_error=True)
                action = next(stages)
                reports = []
                while action["op"] != "finish":
                    result = p.apply(action)
                    if action["op"] == "validate":
                        reports.append(result)
                        self.assertEqual(set(result), {"valid", "diagnostics"})
                        if p.native:
                            self.assertEqual(p.native.call("head"), base)
                            self.assertEqual(set((Path(temp) / "store/drafts").iterdir()), open_drafts)
                            if p.text:
                                self.assertEqual(p.native.call("export_program", tx=p.tx), draft)
                    action = stages.send({"ok": True, "result": result})
                self.assertEqual([r["valid"] for r in reports], [False, True])
                self.assertEqual(reports[0]["diagnostics"][0]["code"], "PY_TYPE" if p.python else "E_PARSE")
                self.assertTrue(grade(p, action["affected"])["success"])

    def test_python_syntax_shape_and_unreachable_unsupported_expression(self):
        fixture = Fixture(19, 0, 1, True)
        key = fixture.policies["refund"]
        file = fixture.paths[key]
        with tempfile.TemporaryDirectory() as temp:
            p = Project("python-text", Path(temp), None, fixture, validation_feedback=True)
            original = p.source(file)
            for old, new, expected in [
                ("min(80,", "min((80,", "PY_SYNTAX"),
                ("-> int", "-> bool", "PY_STRUCTURE"),
                ("min(80, max(0, requested))", "0 if 1 else requested.__class__", "PY_EXPRESSION"),
            ]:
                p.apply({"op": "edit", "file": file, "old": old, "new": new})
                diagnostic, = p.apply({"op": "validate"})["diagnostics"]
                self.assertEqual((diagnostic["code"], diagnostic["entity"]), (expected, file))
                p.apply({"op": "edit", "file": file, "old": new, "new": old})
            self.assertEqual(p.source(file), original)
        with tempfile.TemporaryDirectory() as temp:
            p = Project("python-semantic", Path(temp), None, fixture, validation_feedback=True)
            before = p.apply({"op": "inspect_symbol", "id": key})
            with self.assertRaises(SyntaxError):
                p.apply({"op": "replace_implementation", "id": key, "body": "min(80,"})
            self.assertEqual(p.apply({"op": "inspect_symbol", "id": key}), before)
            self.assertEqual(p.apply({"op": "validate"}), {"valid": True, "diagnostics": []})

    def test_json_syntax_and_rust_record_schema_report_source_path(self):
        fixture = Fixture(19, 0, 1, False)
        file = fixture.paths[fixture.policies["refund"]]
        with tempfile.TemporaryDirectory() as temp:
            p = Project("ainpl-text", Path(temp), ROOT / "target/debug/ainpl", fixture, validation_feedback=True)
            for old, new, expected in [
                ('"returns": "int"', '"returns": ,', "JSON_SYNTAX"),
                ('"returns": "int"', '"returns": 12', "INVALID_RECORD"),
            ]:
                p.apply({"op": "edit", "file": file, "old": old, "new": new})
                report = p.apply({"op": "validate"})
                self.assertFalse(report["valid"])
                diag, = report["diagnostics"]
                self.assertEqual((diag["code"], diag["entity"]), (expected, file))
                p.apply({"op": "edit", "file": file, "old": new, "new": old})
            self.assertEqual(p.apply({"op": "validate"}), {"valid": True, "diagnostics": []})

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
