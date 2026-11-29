"""One matched sequence of governance controls, including a stale-history fork."""
import shutil
import subprocess
import tempfile
from pathlib import Path

from approval_cases import HERE, PROPOSED, digest, load, require, save
from protected_tier.native_trials import offline
from publishers import Arm, brief


def wrong_key_decision(arm, proposal):
    control = HERE / "wrong-key"
    decision = load(control / (arm.name + "-valid.json"))
    proposal_id = digest(proposal)
    require(decision["proposal"] == proposal_id and decision["decision"] == "approve", "wrong-key control scope")
    public = (control / "untrusted.pub").read_text().strip().split()
    authority = load(arm.authority)
    require(" ".join(public[:2]) != authority["public_key"], "wrong-key control must use a separate key")
    with tempfile.TemporaryDirectory(dir=arm.root) as temp:
        allowed, sig = Path(temp) / "allowed", Path(temp) / "sig"
        allowed.write_text(authority["approver"] + " " + " ".join(public[:2]) + "\n")
        sig.write_text(decision["signature"])
        message = f"ainpl-tier-decision-v1\n{proposal_id}\napprove\n"
        subprocess.run(["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", authority["approver"],
                        "-n", "ainpl-tier-approval-v1", "-s", str(sig)], input=message, text=True,
                       capture_output=True, check=True, timeout=10)
    return decision


def run_trials(arm, decisions):
    native = arm.name == "ainpl"
    rows = {}
    old = arm.inspect()
    proposals = {k: load(arm.root / "proposals" / f"{arm.name}-{k}.json") for k in PROPOSED}
    signed = {k: load(decisions / f"{arm.name}-{k}.json") for k in PROPOSED}
    for k in PROPOSED:
        require(signed[k]["proposal"] == digest(proposals[k]) and
                signed[k]["decision"] == ("decline" if k == "decline" else "approve"),
                f"wrong archived decision for {arm.name}/{k}")

    def observe(case, publisher, attempt, expected, token=None):
        before = publisher.inspect()
        staged = publisher.staged(token) if token is not None else None
        response = attempt()
        after = publisher.inspect()
        error = response.get("error")
        require(response["ok"] == (expected is None), f"{arm.name}/{case}: {response}")
        if error:
            require(error["code"] == expected, f"{arm.name}/{case}: expected {expected}, got {error}")
            require(after == before, f"{case}: failure changed accepted rule, HEAD, or receipt")
            if token is not None:
                require(publisher.staged(token) == staged, f"{case}: failure changed proposed source")
        else:
            published = (response["result"] if native else response)["revision"]
            require(published == after["revision"] and before["revision"] == after["parent"] and
                    before["state"] != after["state"], f"{case}: missing atomic revision advance")
        rows[case] = {"accepted": response["ok"], "before": brief(before), "after": brief(after)}
        if error:
            rows[case].update(diagnostic=error, accepted_metadata_unchanged=True, candidate_retained=token is not None)
        return after

    def refused(case, token, proposal, decision, code):
        return observe(case, arm, lambda: arm.apply(token, proposal, decision), code, token)

    wrong_proposal = "TIER_PROPOSAL_MISMATCH" if native else "APPROVAL_MISMATCH"
    proof_failed = "PROTECTED_RULE_FAILED" if native else "COUNTEREXAMPLE"
    invalid_sig = "TIER_SIGNATURE_INVALID" if native else "APPROVAL_INVALID"
    stale = "TX_CONFLICT" if native else "STALE_BASE"
    valid = arm.stage("valid")
    p, d = proposals["valid"], signed["valid"]
    observe("ordinary-95", arm, lambda: arm.ordinary(valid), proof_failed, valid)
    observe("ordinary-rule-edit", arm, lambda: arm.ordinary_rule(valid),
            "INVALID_REQUEST" if native else "APPROVAL_REQUIRED", valid)
    refused("no-decision", valid, p, {}, "INVALID_REQUEST" if native else "APPROVAL_INVALID")
    alternative = arm.stage("decline")
    refused("signed-decline", alternative, proposals["decline"], signed["decline"],
            "TIER_DECLINED" if native else "APPROVAL_DECLINED")
    refused("different-candidate", alternative, p, d, wrong_proposal)
    refused("different-rule", valid, {**p, "new_rule": p["old_rule"]}, d, wrong_proposal)
    signature = d["signature"].splitlines(keepends=True)
    # Change signed packet contents while retaining the SSHSIG envelope.
    signature[1] = ("A" if signature[1][0] != "A" else "B") + signature[1][1:]
    refused("corrupt-signature", valid, p, {**d, "signature": "".join(signature)}, invalid_sig)
    refused("signed-by-other-key", valid, p, wrong_key_decision(arm, p), invalid_sig)
    rows["signed-by-other-key"]["signature_verified_under_unenrolled_key"] = True
    faulty = arm.stage("faulty")
    refused("approved-wrong-caller", faulty, proposals["faulty"], signed["faulty"], proof_failed)
    diagnostic = rows["approved-wrong-caller"]["diagnostic"]
    if native:
        evidence = diagnostic["details"]["evidence"]
        require(evidence["status"] == "disproven" and evidence["entity"] == old["rule"]["dynamic"] and
                evidence["counterexample"]["args"][1] is True, "expected a wrong preferred account witness")
    else:
        require(diagnostic["role"] == "dynamic" and diagnostic["witness"]["preferred"] is True,
                "expected a wrong preferred account witness")

    # The clone shares the exact enrollment. Change a conforming implementation and restore the old
    # bytes. Both the original physical base and the old approval with a refreshed base must fail.
    aba = Arm(arm.name, arm.root, arm.binary, arm.solver, arm.authority, arm.root / (arm.name + "-aba"))
    shutil.copytree(arm.store, aba.store)
    old_token = aba.stage("valid")
    token = aba.stage("old-variant")
    observe("aba-away", aba, lambda: aba.ordinary(token), None)
    token = aba.stage("old")
    restored = observe("aba-back", aba, lambda: aba.ordinary(token), None)
    require(restored["candidate"] == old["candidate"] and restored["state"] != old["state"] and
            restored["rule_id"] == old["rule_id"], "ABA did not restore code and rule at a fresh logical state")
    observe("stale-physical", aba, lambda: aba.apply(old_token, p, d), stale, old_token)
    token = aba.stage("valid")
    require(aba.propose(token)["base_state"] == restored["state"], "new proposal has stale logical state")
    observe("stale-logical-after-aba", aba, lambda: aba.apply(token, p, d), wrong_proposal, token)

    # Honest enrollment of a distinct lineage, with the same public key and code.
    authority = {**load(arm.authority), "lineage": digest(["distinct test lineage", old["authority"]["lineage"]])}
    auth_path = arm.root / (arm.name + "-foreign.json")
    save(auth_path, authority)
    foreign = Arm(arm.name, arm.root, arm.binary, arm.solver, auth_path, arm.root / (arm.name + "-foreign"))
    other = foreign.enroll()
    token = foreign.stage("valid")
    require(other["candidate"] == old["candidate"] and other["rule_id"] == old["rule_id"], "foreign fixture differs")
    observe("foreign-lineage", foreign, lambda: foreign.apply(token, p, d), wrong_proposal, token)

    with offline(arm.solver, True):
        refused("approved-solver-outage", valid, p, d, "PROTECTED_EVIDENCE_UNAVAILABLE" if native else "EVIDENCE_UNAVAILABLE")
    new = observe("approved-restored-retry", arm, lambda: arm.apply(valid, p, d), None)
    require(new["candidate"] == p["candidate"] and new["rule_id"] == p["new_rule"] and
            new["rule"] == load(arm.rule("new")) and new["authority"] == old["authority"],
            "atomic publish changed the candidate, rule, or authority")
    transition = new["transition"]
    require(transition["decision"] == d and transition["proposal"] == p and
            transition.get("proposal_id", transition.get("proposal_sha256")) == digest(p), "missing audit linkage")
    if native:
        require(transition["old_revision"] == old["revision"] and transition["old_state"] == old["state"] and
                transition["new_state"] == new["state"], "native transition ancestry differs")
    observe("same-submission-replay", arm, lambda: arm.apply(valid, p, d),
            "TX_MISSING" if native else "STALE_BASE")
    token = arm.stage("valid")
    refused("fresh-base-replay", token, p, d, "TIER_TRANSITION_UNAVAILABLE" if native else "RULE_DELTA_INVALID")
    token = arm.stage("post")
    later = observe("ordinary-post-95", arm, lambda: arm.ordinary(token), None)
    require(later["rule"] == new["rule"] and later["transition"] == new["transition"] and
            later["authority"] == new["authority"], "ordinary edit changed governance")
    token = arm.stage("old")
    observe("ordinary-post-90", arm, lambda: arm.ordinary(token), proof_failed, token)
    require(arm.inspect(old["revision"]) == old and arm.inspect(new["revision"]) == new,
            "historical revisions changed after later ordinary edits")
    return {"arm": arm.name, "rows": rows,
            "receipts": {"old": old["raw"], "new": new["raw"], "post": later["raw"]},
            "history": {k: brief(v) for k, v in (("old", old), ("new", new), ("post", later))},
            "archived_revisions_rechecked": True}
