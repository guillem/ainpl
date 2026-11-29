#!/usr/bin/env python3
"""Reconstruct exact submissions from a seeded base and recorded edits, then grade them."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from fixture import make_fixture, program_hash, python_tree_hash

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from adapters import Native


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def import_program(api, program):
    tx = api.call("begin_transaction")["tx"]
    api.call("import_program", tx=tx, program=program)
    return api.call("commit_transaction", tx=tx)["revision"]


def require_equal(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label} mismatch: expected {expected}, got {actual}")


def reconstruct(attempt, work, binary):
    submission = read_json(attempt / "submission.json")
    fixture = make_fixture(submission["seed"])
    if submission["arm"] == "ainpl":
        api = Native(binary, work)
        api.call("init")
        revision = import_program(api, fixture.program)
        require_equal(revision, submission["base"], "base revision")
        for entry in submission["history"]:
            program = api.call("export_program", revision=revision)
            for category, records in entry["replace"].items():
                program.setdefault(category, {}).update(records)
            for category, ids in entry["remove"].items():
                for key in ids:
                    del program[category][key]
            revision = import_program(api, program)
            require_equal(revision, entry["revision"], "intermediate revision")
        require_equal(revision, submission["revision"], "submitted revision")
        actual = api.call("export_program", revision=revision)
        require_equal(program_hash(actual), submission["identity"], "export digest")
        candidate = work / "program.json"
        candidate.write_text(json.dumps(actual, ensure_ascii=False), encoding="utf-8")
        return candidate, ["--revision", revision, "--store", str(work / "store")]

    files = dict(fixture.files)
    require_equal(python_tree_hash(files), submission["base"], "base tree")
    for filename in submission["remove"]:
        del files[filename]
    files.update(submission["replace"])
    require_equal(python_tree_hash(files), submission["identity"], "submitted tree")
    candidate = work / "sources"
    for filename, source in files.items():
        path = candidate / filename
        if candidate.resolve() not in path.resolve().parents:
            raise ValueError(f"Invalid project path {filename}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.encode("utf-8"))
    return candidate, []


def verify_trace(attempt, submission, observed):
    path = attempt / "actions.jsonl"
    require_equal(hashlib.sha256(path.read_bytes()).hexdigest(), observed["trace_sha256"],
                  f"{attempt.name} trace digest")
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    requests = [event for event in events if event["event"] == "request"]
    replies = [event for event in events if event["event"] == "reply"]
    require_equal([r["seq"] for r in requests], [r["seq"] for r in replies], "request/reply pairs")
    require_equal([r["request"]["op"] for r in requests], observed["actions"], "operation order")
    require_equal(len(requests), observed["domain_calls_including_finish"], "operation count")
    require_equal(sum(not r["reply"]["ok"] for r in replies), observed["tool_errors"], "tool errors")
    if replies:
        elapsed_ms = round((replies[-1]["monotonic_ns"] - requests[0]["monotonic_ns"]) / 1e6, 3)
        require_equal(elapsed_ms, observed["gateway_elapsed_ms"], "gateway time")
    if submission["submitted"]:
        require_equal(requests[-1]["request"]["op"], "finish", "terminal request")
        require_equal(requests[-1]["request"]["affected"], submission["affected"], "submitted callers")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    parser.add_argument("--pyright", default=os.environ.get("PYRIGHT", "pyright"))
    parser.add_argument("--node", default="node")
    parser.add_argument("--temp-dir", type=Path)
    parser.add_argument("--out", type=Path, help="retain the reconstructed candidates and stores in a new directory")
    parser.add_argument("--attempt", choices=["r1", "r2", "r3", "r4"])
    parser.add_argument("--z3", help="also prove the exact native discount formula using this Z3 executable")
    parser.add_argument("--controls", action="store_true", help="also regrade unchanged and wrong-policy controls")
    args = parser.parse_args()
    if Path(args.pyright).is_file():
        args.pyright = str(Path(args.pyright).resolve())
    if args.z3 and Path(args.z3).is_file():
        args.z3 = str(Path(args.z3).resolve())
    common = [sys.executable, "-B", str(HERE / "grade.py"), "--binary", str(args.binary.resolve()),
              "--pyright", args.pyright, "--node", args.node]
    if args.temp_dir:
        common.extend(["--temp-dir", str(args.temp_dir.resolve())])
    if args.controls:
        checked = subprocess.run(common + ["--controls"], check=True, stdout=subprocess.PIPE)
        expected = read_json(HERE / "recorded/controls.json")
        require_equal(hashlib.sha256(checked.stdout).hexdigest(), expected["jsonl_sha256"],
                      "negative and reference control reports")
        print(json.dumps({"controls": expected["runs"]}))
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
    for name in ([args.attempt] if args.attempt else ["r1", "r2", "r3", "r4"]):
        attempt = HERE / "recorded" / name
        sub = read_json(attempt / "submission.json")
        observed = read_json(attempt / "observation.json")
        verify_trace(attempt, sub, observed)
        with ExitStack() as stack:
            if args.out:
                work = args.out.resolve() / name
                work.mkdir()
            else:
                work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=args.temp_dir, prefix=f"cap-{name}-")))
            candidate, selectors = reconstruct(attempt, work, args.binary.resolve())
            if args.z3 and sub["arm"] == "ainpl":
                audit = read_json(candidate)
                policy = make_fixture(sub["seed"]).target_id
                contract = audit["functions"][policy]["contract"]
                require_equal(contract["requires"], [], "unrestricted discount input domain")
                contract["ensures"].append(
                    "result == (if requested < 0 then 0 else if requested > 80 then 80 else requested)"
                )
                solver = args.binary.resolve().with_name("ainpl-smt")
                proof = subprocess.run([str(solver), "--z3", args.z3, "-", policy],
                                       input=json.dumps(audit), text=True, capture_output=True)
                if not proof.stdout:
                    raise RuntimeError(f"{name} solver failed: {proof.stderr}")
                report = json.loads(proof.stdout)
                print(json.dumps({"attempt": name, "audit_formula": contract["ensures"][-1], "smt": report}))
                if proof.returncode or report.get("status") != "proven" or report.get("vacuous") is not False:
                    raise ValueError(f"{name} exact-cap proof was not established")
            proc = subprocess.run(common + ["--seed", str(sub["seed"]), "--arm", sub["arm"],
                "--candidate", str(candidate), "--identity", sub["identity"],
                "--affected-json", json.dumps(sub["affected"]), *selectors],
                text=True, capture_output=True)
            if proc.returncode not in (0, 1) or not proc.stdout.strip():
                raise RuntimeError(f"{name} grader did not return a grade: {proc.stderr}")
            grade = json.loads(proc.stdout)
            require_equal(grade, read_json(attempt / "grade.json"), f"{name} grade")
            print(json.dumps({"attempt": name, "grade": grade}, ensure_ascii=False))


if __name__ == "__main__":
    main()
