"""Reconstruct the four submitted migrations and replay their grades without a model."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from evidence import (HERE, Native, program_hash, python_tree_hash, read_json, require,
                      save, sha, trace_metrics)
from cap_review.fixture import write_tree
from fixture import SEEDS, control_candidate, make_fixture
from grade import grade_candidate

ROOT = HERE.parents[1]
RECORD = HERE / "recorded"
AUDIT = ("result == (let cap = if preferred then 90 else 80 in "
         "if requested < 0 then 0 else if requested > cap then cap else requested)")


def replace_records(records, delta):
    for key in delta["remove"]:
        del records[key]
    records.update(delta["put"])


def import_revision(api, program):
    tx = api.call("begin_transaction")["tx"]
    api.call("import_program", tx=tx, program=program)
    return api.call("commit_transaction", tx=tx)["revision"]


def reconstruct(sub, work, binary):
    fixture = make_fixture(sub["seed"])
    if sub["arm"] == "python":
        files = dict(fixture.files)
        require(python_tree_hash(files), sub["base"], "base tree digest")
        replace_records(files, sub["sources"])
        require(python_tree_hash(files), sub["identity"], "candidate tree digest")
        candidate = work / "sources"
        write_tree(candidate, files)
        return candidate, {}
    api = Native(binary, work)
    api.call("init")
    revision = import_revision(api, fixture.program)
    require(revision, sub["base"], "base revision")
    for step in sub["history"]:
        p = api.call("export_program", revision=revision)
        for category, delta in step["delta"].items():
            replace_records(p.setdefault(category, {}), delta)
        revision = import_revision(api, p)
        require(revision, step["revision"], "intermediate revision")
    require(revision, sub["revision"], "published revision")
    selectors = {"store": work / "store", "revision": revision}
    if "draft" in sub:
        tx = api.call("begin_transaction")["tx"]
        api.call("import_program", tx=tx, program=sub["draft"])
        selectors = {"store": work / "store", "tx": tx}
        p = api.call("export_program", tx=tx)
    else:
        p = api.call("export_program", revision=revision)
    require(program_hash(p), sub["identity"], "candidate program digest")
    path = work / "program.json"
    save(path, p)
    return path, selectors


def prove(candidate, binary, z3, policy):
    audit = read_json(candidate)
    contract = audit["functions"][policy]["contract"]
    require(contract["requires"], [], "open entry domain")
    contract["ensures"].append(AUDIT)
    proc = subprocess.run([str(binary.with_name("ainpl-smt")), "--z3", z3, "-", policy],
                          input=json.dumps(audit), text=True, capture_output=True)
    if not proc.stdout:
        raise ValueError(f"solver failed: {proc.stderr}")
    result = json.loads(proc.stdout)
    for field, expected in (("status", "proven"), ("entry_query", "sat"),
                            ("violation_query", "unsat"), ("vacuous", False)):
        require(result.get(field), expected, "exact-policy proof " + field)
    require(proc.returncode, 0, "proof return code")
    return {"formula": AUDIT, "policy": policy, "result": result}


def replay(name, work, binary, pyright, node, z3, temp):
    folder = RECORD / name
    sub = read_json(folder / "submission.json")
    obs = read_json(folder / "observation.json")
    trace = (folder / "actions.jsonl").read_bytes()
    require(sha(trace), obs["trace_sha256"], "trace digest")
    require(trace_metrics(trace), obs["gateway"], "gateway measurements")
    if sub["submitted"]:
        terminal = [json.loads(line)["request"] for line in trace.splitlines() if json.loads(line)["event"] == "request"][-1]
        require(terminal["op"], "finish", "final request")
        for field in ("affected", "transitive"):
            require(terminal[field], sub[field], "submitted " + field)
    candidate, selector = reconstruct(sub, work, binary)
    grade = grade_candidate(sub["seed"], sub["arm"], candidate, binary=binary, pyright=pyright,
                            identity=sub["identity"], affected=sub["affected"], transitive=sub["transitive"],
                            node=node, temp=temp, **selector)
    require(grade, read_json(folder / "grade.json"), "independent grade")
    result = {"attempt": name, "submitted": sub["submitted"], "success": grade["success"], "identity": sub["identity"]}
    if z3 and sub["arm"] == "ainpl" and grade["success"]:
        proof = prove(candidate, binary, z3, make_fixture(sub["seed"]).target_id)
        frozen = read_json(folder / "proof.json")
        require(proof["formula"], frozen["formula"], "proof formula")
        for field in ("entity", "status", "entry_query", "violation_query", "vacuous", "method"):
            require(proof["result"][field], frozen["result"][field], "proof " + field)
        result["proof"] = proof["result"]
    return result


def resolve_tool(name):
    return str(Path(name).resolve()) if name and Path(name).is_file() else name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    parser.add_argument("--pyright", default=os.environ.get("PYRIGHT", "pyright"))
    parser.add_argument("--z3", help="also verify the exact native policy in an audit copy")
    parser.add_argument("--node", default="node")
    parser.add_argument("--controls", action="store_true")
    parser.add_argument("--attempt", choices=("r1", "r2", "r3", "r4"))
    parser.add_argument("--out", type=Path, help="retain candidates and stores in a new directory")
    parser.add_argument("--temp-dir", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve()
    pyright, z3, node = map(resolve_tool, (args.pyright, args.z3, args.node))
    if args.controls:
        cmd = [sys.executable, "-B", str(HERE / "grade.py"), "--controls", "--binary", str(binary),
               "--node", node, "--pyright", pyright]
        if args.temp_dir:
            cmd.extend(["--temp-dir", str(args.temp_dir.resolve())])
        actual = subprocess.check_output(cmd, text=True)
        require([json.loads(row) for row in actual.splitlines()], read_json(RECORD / "controls.json"),
                "negative and reference control findings")
        print(json.dumps({"control_reports": len(actual.splitlines()), "matched_frozen_findings": True}))
    with ExitStack() as stack:
        if args.out:
            directory = args.out.resolve()
            directory.mkdir(parents=True, exist_ok=False)
        else:
            directory = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=args.temp_dir)))
        if args.controls and z3:
            for seed in SEEDS:
                fixture = make_fixture(seed)
                path = directory / f"wrong-tier-{seed}.json"
                save(path, control_candidate(fixture, "ainpl", "wrong-tier"))
                proof = prove(path, binary, z3, fixture.target_id)
                print(json.dumps({"control": "wrong-tier", "seed": seed,
                                  "policy_proof": proof["result"], "migration_accepted": False}))
        for name in [args.attempt] if args.attempt else ["r1", "r2", "r3", "r4"]:
            work = directory / name
            work.mkdir()
            print(json.dumps(replay(name, work, binary, pyright, node, z3, args.temp_dir)))


if __name__ == "__main__":
    main()
