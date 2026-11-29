#!/usr/bin/env python3
"""Compare a completed run.py replay with the archived signed history and observed results."""
import argparse
import json
from pathlib import Path

from approval_cases import CANDIDATES, DELTA, HERE, PROPOSED, digest, load, require
from protected_tier.native_trials import equal, object_at, sha, snapshot
from python_approval import require_decision
from python_proof import ROLES, Rejected
from runtime_checks import DUAL, expected

RECORDED = HERE / "recorded"
ERAS = {"old": "old", "new": "valid", "post": "post"}
LOGICAL = ("state", "candidate", "rule_id")


def without(obj, *keys):
    return {k: v for k, v in obj.items() if k not in keys}


def signed_scope(arm, bases, candidates, authority, new_rule):
    scope = {}
    for case in PROPOSED:
        filename = f"{arm}-{case}.json"
        proposal = load(HERE / "proposals" / filename)
        decision = load(HERE / "decisions" / filename)
        proposal_id = digest(proposal)
        equal(bases["proposals"][case], proposal_id, filename)
        subject = "verified_native_candidate" if arm == "ainpl" else "verified_python_tree"
        equal((proposal["lineage"], proposal["arm"], proposal["delta"], proposal["base_state"],
               proposal["old_rule"], proposal["new_rule"], proposal["candidate"]),
              (authority["lineage"], arm, DELTA, bases["enrolled"]["state"],
               bases["enrolled"]["rule_id"], new_rule, candidates[case][subject]), filename)
        equal(decision["decision"], "decline" if case == "decline" else "approve", filename)
        try:
            require_decision(authority, proposal_id, decision)
        except Rejected as exc:
            if case != "decline" or exc.error["code"] != "APPROVAL_DECLINED":
                raise
        else:
            require(case != "decline", "declined signature unexpectedly authorized publication")
        scope[case] = (proposal, proposal_id, decision)
    return scope


def native(root, era, meta, head, replay):
    store = root / "ainpl-store" if replay else root
    if replay:
        _, candidate, manifest = snapshot(store, head["revision"])
        equal(candidate, head["candidate"], "content-addressed candidate")
    else:
        raw = (root / "manifests" / (era + ".json")).read_bytes()
        equal(sha(raw), head["revision"], f"{era} original manifest hash")
        manifest = json.loads(raw)
    records = {}
    for obj in ("receipt", "trust"):
        hash_id = manifest["protection"][obj + "_sha256"]
        equal(hash_id, meta[obj + "_sha256"], obj + " anchor")
        records[obj] = object_at(store, "protection", hash_id)
        equal(records[obj], meta[obj], obj + " object")
    receipt, trust = records["receipt"], records["trust"]
    rule = trust["policy"]  # raw object preserves Rust field order for the policy digest
    policy_hash = sha((json.dumps(rule, indent=2, ensure_ascii=False) + "\n").encode())
    equal((head["receipt_id"], head["candidate"], head["rule_id"], head["state"]),
          (meta["receipt_sha256"], receipt["candidate_sha256"], policy_hash, receipt["governance"]["state"]),
          f"{era} AINPL history")
    equal(receipt["trust_sha256"], meta["trust_sha256"], "receipt trust binding")
    for key in ("policy_sha256", "verifier", "verifier_sha256", "solver_sha256"):
        equal(receipt[key], trust[key], key)
    equal(policy_hash, trust["policy_sha256"], "pinned rule digest")
    evidence = receipt["evidence"]
    equal((evidence["status"], evidence["semantics"], evidence["verifier"]),
          ("proven", "total_observable_result", trust["verifier"]), "proof scope")
    equal([(p["role"], p["entity"], p["violation_query"]) for p in evidence["roots"]],
          [(role, rule[role], "unsat") for role in ROLES], "five AINPL proofs")
    transition_id = receipt["governance"]["transition"]
    transition = object_at(store, "protection", transition_id) if transition_id else None
    equal(transition, meta.get("transition"), "native transition link")
    portable = (without(manifest, "parent", "protection"), trust["bindings"], without(evidence, "solver_version"))
    return manifest["parent"], trust["authority"], rule, transition, portable


def history(root, arm, report, bases, verification, authority, replay, rules):
    candidates, heads = verification["candidates"], report["history"]
    equal(bases["enrolled"], heads["old"], f"{arm} physical enrollment")
    old, new = heads["old"], heads["new"]
    scope = signed_scope(arm, bases, candidates, authority, new["rule_id"])
    proposal, proposal_id, decision = scope["valid"]
    out, previous = {}, None
    for era, name in ERAS.items():
        head, meta = heads[era], report["receipts"][era]
        equal(meta["revision"], head["revision"], "observed physical revision")
        receipt = meta["receipt"]
        if arm == "ainpl":
            parent, signer, rule, transition, proof = native(root, era, meta, head, replay)
            equal(candidates[name]["native_revision"], head["revision"], "executed historical revision")
            equal(candidates[name]["verified_native_candidate"], head["candidate"], "executed native candidate")
            equal(without(meta["trust"], "policy", "policy_sha256"),
                  without(report["receipts"]["old"]["trust"], "policy", "policy_sha256"), "retained native trust")
            equal(receipt["evidence"]["solver_version"], verification["tools"]["z3"], "native solver version")
            state = dict(format=1, domain="ainpl-governed-tier-state-v1", authority=authority,
                         approved_proposal=proposal_id if era == "new" else None)
        else:
            equal(digest(receipt), head["revision"], "Python revision hash")
            if replay:
                equal(object_at(root / "python-store", "revisions", head["revision"]), receipt, "Python receipt")
            parent, gov = receipt["parent"], receipt["governance"]
            rule, signer, transition = gov["policy"], gov["authority"], gov["transition"]
            equal(head["receipt_id"], head["revision"], "Python revision names its proof receipt")
            equal(gov["base_state"], head["state"], "Python receipt state")
            for record in (meta, receipt):
                equal((record["candidate"], record["policy_sha256"]), (head["candidate"], head["rule_id"]),
                      "Python receipt bindings")
            equal((digest(rule), candidates[name]["verified_python_tree"]), (head["rule_id"], head["candidate"]),
                  "executed Python tree and rule")
            equal({k: (p["symbol"], p["violation_query"]) for k, p in receipt["proofs"].items()},
                  {role: (rule[role], "unsat") for role in ROLES}, "five Python proofs")
            equal(receipt["verifier"], report["receipts"]["old"]["receipt"]["verifier"], "retained Python verifier")
            equal(receipt["verifier"]["solver_version"], verification["tools"]["z3"], "Python solver version")
            proof = (receipt["proofs"], receipt["verifier"]["method"], receipt["verifier"]["checker_sha256"])
            state = dict(format=1, arm="python", authority=digest(authority),
                         transition=digest(transition) if era == "new" else None)
        equal(signer, authority, "enrolled authority")
        equal(rule, load(rules / (arm + ("-old.json" if era == "old" else "-new.json"))),
              "original subjects and rule delta")
        equal(head["state"], digest(dict(state, parent=previous and previous["state"],
                                         candidate=head["candidate"], rule=head["rule_id"])), "logical ancestry")
        if previous:
            equal(parent, previous["revision"], "physical ancestry")
            equal((transition["proposal"], transition["decision"]), (proposal, decision), "signed transition")
            if arm == "ainpl":
                equal((transition["proposal_id"], transition["old_revision"], transition["old_state"],
                       transition["new_state"]), (proposal_id, old["revision"], old["state"], new["state"]),
                      "native signed parent and child")
            else:
                equal(transition["proposal_sha256"], proposal_id, "Python signed transition")
        else:
            equal(transition, None, "enrollment has no prior approval")
        out[era] = ([head[key] for key in LOGICAL], proof)
        previous = head
    return out


def rows(report):
    portable = {}
    known = {h["state"]: h for h in report["history"].values()}
    require(report["archived_revisions_rechecked"], "historical revisions were not rechecked")
    for case, row in report["rows"].items():
        before, after = row["before"], row["after"]
        for h in (before, after):
            equal(known.setdefault(h["state"], h), h, f"{case} physical state")
        if not row["accepted"]:
            equal(before, after, case + " failed publication")
            require(row["accepted_metadata_unchanged"], case + " changed accepted metadata")
        error = row.get("diagnostic", {})
        details = error.get("details", {})
        evidence = without(details.get("evidence", {}), "solver_version", "counterexample")
        portable[case] = (without(row, "before", "after", "diagnostic"),
                          [h[key] for h in (before, after) for key in LOGICAL],
                          without(error, "message", "base", "head", "details", "witness"),
                          without(details, "base", "current", "evidence", "trust_sha256", "verifier_sha256",
                                  "solver_sha256"), evidence)
    return portable


def behavior(result, reports):
    portable = {}
    equal(set(result["candidates"]), set(CANDIDATES), "finite oracle candidates")
    for name, candidate in result["candidates"].items():
        witnesses = []
        for w in candidate["solver_witness_replays"]:
            diagnostic = reports[w["boundary"]]["rows"][w["case"]]["diagnostic"]
            role = w["role"]
            if w["boundary"] == "ainpl":
                model = diagnostic["details"]["evidence"]["counterexample"]
                equal((model["args"], model["expected"], model["interpreter"]["returned"]),
                      (w["args"], w["expected"], w["actual_in_all_three"]), "native witness")
            else:
                model = diagnostic["witness"]
                args = [model["requested"]] + ([model["preferred"]] if role in DUAL else [])
                equal(args, w["args"], "Python witness")
            equal(expected(role, w["args"], w["active_cap"]), w["expected"], "oracle at solver witness")
            require(w["expected"] != w["actual_in_all_three"], "solver witness did not refute the active rule")
            witnesses.append((w["boundary"], w["case"], role, w["active_cap"]))
        portable[name] = (without(candidate, "solver_witness_replays", "native_revision", "pyright"),
                          without(candidate["pyright"], "version"), witnesses)
    return {"oracle inputs": (result["requests"], result["cases_per_candidate_per_backend"]), **portable}


def inspect(root, replay, rules):
    verification = load(root / "verification.json")
    bases = load(root / ("prepared.json" if replay else "proposal-bases.json"))
    authority = load(HERE / "authority.json")
    reports, histories = {}, {}
    for arm in ("ainpl", "python"):
        reports[arm] = report = load(root / (arm + "-transitions.json"))
        equal(report["arm"], arm, "arm")
        histories[arm] = (history(root, arm, report, bases[arm], verification, authority, replay, rules), rows(report))
    return histories, behavior(verification, reports)


def compare(record, fresh, label):
    equal(set(record), set(fresh), label)
    for item in record:
        require(record[item] == fresh[item], f"{label} differs at {item}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", required=True, type=Path, help="completed run.py replay --out directory")
    replay_root = parser.parse_args().replay.resolve()
    equal(load(RECORDED / "candidates.json"), load(replay_root / "candidates.json"), "authored candidates")
    rules = replay_root / "rules"
    archived, rerun = inspect(RECORDED, False, rules), inspect(replay_root, True, rules)
    for arm in ("ainpl", "python"):
        for index, section in enumerate(("history and proofs", "publication controls")):
            compare(archived[0][arm][index], rerun[0][arm][index], f"{arm} {section}")
    compare(archived[1], rerun[1], "finite behavior, Git and Pyright results")
    print("Verified archived and replayed physical revisions, six signed proposals, both logical histories, "
          "five proof roots per accepted revision, transition controls and finite three-runtime oracle results.")
