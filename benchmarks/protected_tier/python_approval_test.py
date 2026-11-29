"""Regression checks for authority scope and portable ancestry in the Python publisher."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from candidates import candidate, change_function, policy
from python_approval import NAMESPACE, SSH_KEYGEN, authority_check, require_decision
from python_gate import apply_transition, enroll, load_head, propose, publish
from python_proof import Rejected
from tier_review.fixture import write_tree


class GovernanceTests(unittest.TestCase):
    def check_code(self, code, action, *args):
        with self.assertRaises(Rejected) as caught:
            action(*args)
        self.assertEqual(code, caught.exception.error["code"], caught.exception.error)

    def test_only_single_literal_principal_and_wire_key_can_enroll(self):
        raw = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(32)
        key = "ssh-ed25519 " + base64.b64encode(raw).decode()
        anchor = dict(format=1, approver="test-reviewer_1", public_key=key, lineage="1" * 64)
        self.assertEqual(authority_check(anchor), anchor)
        for fields in ({"approver": "*"}, {"approver": "a,b"}, {"format": True},
                       {"public_key": key + "\n"}, {"public_key": "ssh-ed25519 " + "A" * 68}):
            self.check_code("AUTHORITY_INVALID", authority_check, dict(anchor, **fields))

    @unittest.skipUnless(os.environ.get("AINPL_Z3"), "set AINPL_Z3 for the real solver")
    def test_proposal_cannot_survive_changed_then_restored_ancestry(self):
        with tempfile.TemporaryDirectory() as scratch:
            # Ephemeral unit-test signer in its own trust domain. Trial replay uses archived decisions.
            root = Path(scratch)
            key = root / "unit-signing-key"
            subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            anchor = dict(format=1, approver="unit-test", lineage="8" * 64,
                          public_key=" ".join(Path(str(key) + ".pub").read_text().split()[:2]))
            authority = root / "authority.json"
            authority.write_text(json.dumps(anchor))
            fx, _, old = candidate(419, "correct")
            rule = root / "rule.json"
            rule.write_text(json.dumps(policy(fx, False)))
            source = root / "source"
            write_tree(source, old)
            a, b = root / "a", root / "b"
            z3 = Path(os.environ["AINPL_Z3"])
            base = enroll(a, source, rule, z3, authority)["revision"]
            other = enroll(b, source, rule, z3, authority)["revision"]
            self.assertEqual(publish(a, source, base)["revision"], base)
            new = dict(old)
            change_function(new, fx.target_symbol, lambda body: body.replace("90", "95"))
            write_tree(source, new)
            signed = propose(a, source, base)
            self.assertEqual(signed["proposal"], propose(b, source, other)["proposal"])
            proposal = root / "proposal.json"
            proposal.write_text(json.dumps(signed["proposal"]))
            hash_id = signed["proposal_sha256"]
            data = f"ainpl-tier-decision-v1\n{hash_id}\napprove\n".encode()
            arm = subprocess.run([SSH_KEYGEN, "-Y", "sign", "-f", str(key), "-n", NAMESPACE],
                                 input=data, check=True, capture_output=True).stdout.decode()
            decision = dict(proposal=hash_id, decision="approve", signature=arm)
            self.check_code("APPROVAL_INVALID", require_decision, anchor, hash_id, dict(decision, decision="decline"))
            envelope = root / "decision.json"
            envelope.write_text(json.dumps(decision))
            accepted = apply_transition(a, source, base, proposal, envelope)
            head = accepted["revision"]
            self.assertEqual(load_head(a, base)[1]["governance"]["policy"]["format"], 1)
            self.assertEqual(load_head(a)[1]["governance"]["transition"]["decision"], decision)
            self.assertEqual(publish(a, source, head)["revision"], head)

            _, _, equivalent = candidate(419, "equivalent")
            write_tree(source, equivalent)
            step = publish(b, source, other)["revision"]
            write_tree(source, old)
            restored = publish(b, source, step)["revision"]
            self.assertNotEqual(load_head(b)[1]["governance"]["base_state"], signed["proposal"]["base_state"])
            write_tree(source, new)
            self.check_code("APPROVAL_MISMATCH", apply_transition, b, source, restored, proposal, envelope)
            self.assertEqual(load_head(b)[0], restored)


if __name__ == "__main__":
    unittest.main()
