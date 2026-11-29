"""Regression checks for the protected Python subset, proof, evidence and publication boundary."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from candidates import candidate, policy
from python_gate import enroll, load_head, new_verifier, publish, sync_directory
from python_proof import Rejected, prove
from tier_review.fixture import write_tree


class ProtectedPythonTests(unittest.TestCase):
    def setUp(self):
        fixture, _, self.files = candidate(419, "correct")
        self.policy = policy(fixture, False)
        self.z3 = os.environ.get("AINPL_Z3")

    def rejected(self, code, action):
        with self.assertRaises(Rejected) as caught:
            action()
        self.assertEqual(caught.exception.error["code"], code)
        return caught.exception.error

    def verify(self, files):
        return prove({name: raw.encode() for name, raw in files.items()}, self.policy, self.z3)

    def test_unrelated_published_function_cannot_rebind_a_module(self):
        # All production bodies must pass the grammar even when no protected route calls them.
        self.files["reporting.py"] += ("\n\ndef alter(requested: int) -> int:\n"
                                       "    globals()['audit_bucket'] = int\n    return requested\n")
        self.rejected("UNSUPPORTED", lambda: self.verify(self.files))

    def test_module_isolation_and_completeness(self):
        for text in ("from __future__ import annotations\n", "class C: pass\n",
                     "min = max\n", "import sys\n"):
            with self.subTest(text=text):
                altered = dict(self.files, **{"reporting.py": text + self.files["reporting.py"]})
                self.rejected("UNSUPPORTED", lambda: self.verify(altered))
        del self.files["reporting.py"]
        self.rejected("COVERAGE", lambda: self.verify(self.files))

    def test_inconclusive_answers_fail_closed(self):
        for stdout in ("unknown", "unsat\nunsat", "(error \"no proof\")"):
            reply = subprocess.CompletedProcess([], 0, stdout, "")
            with self.subTest(stdout=stdout), patch("python_proof.subprocess.run", return_value=reply):
                self.z3 = Path("fake")
                self.rejected("EVIDENCE_UNAVAILABLE", lambda: self.verify(self.files))
        with patch("python_proof.subprocess.run", side_effect=subprocess.TimeoutExpired([], 5)):
            self.rejected("EVIDENCE_UNAVAILABLE", lambda: self.verify(self.files))

    def test_checked_calls_respect_python_evaluation(self):
        if not self.z3:
            self.skipTest("set AINPL_Z3 for the real solver")
        bad = ("\n\ndef check(requested: int, preferred: bool) -> bool:\n"
               "    assert requested != 104729\n    return preferred\n")
        self.files["pricing.py"] += bad
        good = dict(self.files)
        for file, replacement in (("accounts.py", "pricing.check(requested, preferred)"),):
            self.files[file] = self.files[file].replace("requested, preferred)", f"requested, {replacement})")
            # For negative inputs the branch never reaches the rare failing assertion.
            good[file] = good[file].replace("requested, preferred)",
                "requested, pricing.check(requested, preferred) if requested < 0 else preferred)")
        error = self.rejected("COUNTEREXAMPLE", lambda: self.verify(self.files))
        self.assertEqual(error["witness"]["requested"], 104729)
        self.assertEqual(set(self.verify(good)), set(self.policy) - {"format"})

    def test_solver_digest_checked_before_launch(self):
        with tempfile.TemporaryDirectory() as scratch:
            changed = Path(scratch) / "changed"
            changed.write_bytes(b"different executable")
            with patch("python_gate.subprocess.run") as launch:
                self.rejected("EVIDENCE_UNAVAILABLE", lambda: new_verifier(changed, "0" * 64))
            launch.assert_not_called()

    def test_sync_failure_after_visible_publication_names_the_revision(self):
        if not self.z3:
            self.skipTest("set AINPL_Z3 for the real solver")
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            sources, store = root / "sources", root / "store"
            write_tree(sources, self.files)
            policy_file = root / "policy.json"
            policy_file.write_text(json.dumps(self.policy))

            def fail_sync_at(directory):
                def sync(path):
                    if path == directory:
                        raise OSError("simulated directory sync failure")
                    sync_directory(path)
                return patch("python_gate.sync_directory", side_effect=sync)

            with fail_sync_at(root):
                outcome = self.rejected("HEAD_DURABILITY_UNKNOWN",
                                        lambda: enroll(store, sources, policy_file, Path(self.z3)))
            self.assertIs(outcome["published"], True)
            base = load_head(store)[0]
            self.assertEqual(outcome["revision"], base)
            _, _, good = candidate(419, "equivalent")
            write_tree(sources, good)
            with fail_sync_at(store):
                outcome = self.rejected("HEAD_DURABILITY_UNKNOWN", lambda: publish(store, sources, base))
                fresh = load_head(store)[0]
                self.assertNotEqual(fresh, base)
                self.assertIs(outcome["published"], True)
                self.assertEqual(outcome["revision"], fresh)
                noop = self.rejected("HEAD_DURABILITY_UNKNOWN", lambda: publish(store, sources, fresh))
                self.assertIs(noop["published"], True)
                self.assertEqual(noop["revision"], fresh)

    def test_repair_stale_publication_and_missing_evidence(self):
        if not self.z3:
            self.skipTest("set AINPL_Z3 for the real solver")
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            z3 = root / "solver"
            z3.symlink_to(self.z3)
            sources, store = root / "sources", root / "store"
            write_tree(sources, self.files)
            policy_file = root / "policy.json"
            policy_file.write_text(json.dumps(self.policy))
            base = enroll(store, sources, policy_file, z3)["revision"]
            _, _, wrong = candidate(419, "dynamic")
            write_tree(sources, wrong)
            self.rejected("COUNTEREXAMPLE", lambda: publish(store, sources, base))
            self.assertEqual(load_head(store)[0], base)
            _, _, good = candidate(419, "equivalent")
            write_tree(sources, good)
            z3.unlink()
            self.rejected("EVIDENCE_UNAVAILABLE", lambda: publish(store, sources, base))
            self.assertEqual(load_head(store)[0], base)
            z3.symlink_to(self.z3)
            revision = publish(store, sources, base)["revision"]
            self.assertNotEqual(base, revision)
            self.rejected("STALE_BASE", lambda: publish(store, sources, base))
            self.assertEqual(load_head(store)[0], revision)


if __name__ == "__main__":
    unittest.main()
