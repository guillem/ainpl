#!/usr/bin/env python3
"""Independent oracle, source audit and negative controls for the tier signature migration."""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
sys.path.insert(0, str(BENCH))
from adapters import Native
from cap_review.fixture import canonical, program_hash, python_tree_hash, read_tree, write_tree
from cap_review.grade import PYRIGHT_VERSION, run_public_tests
from tier_review.fixture import SEEDS, control_candidate, make_fixture
from tier_review.scope import native_scope, python_scope, scope_passed, standard_policy_tests

CONTROLS = ("unchanged", "missed-caller", "wrong-tier", "reference")


def oracle(f):
    """Construct inputs and answers from route requirements, independent of candidate or control code."""
    points = [-2147483648, -100, -1, 0, 1, 35, 78, 79, 80, 81, 89, 90, 91, 94, 95,
              99, 100, 101, 2147483647]
    rng = random.Random(f.seed ^ 0xD28C)
    points += rng.sample([x for x in range(-75, 175) if x not in points], 9)
    cases = []
    for request in points:
        for role in ("standard", "preferred", "dynamic", "relay", "policy", "checkout",
                     "refund", "checkout_policy", "refund_policy", "reporting"):
            has_flag = role in ("policy", "dynamic", "relay")
            for tier in ((False, True) if has_flag else (role == "preferred",)):
                args = [request, tier] if has_flag else [request]
                if role in ("checkout", "checkout_policy"):
                    cap = 100
                elif role in ("refund", "refund_policy"):
                    cap = 80
                elif role == "reporting":
                    cap = 7
                else:
                    cap = 90 if tier else 80
                discount = min(cap, max(request, 0))
                payable = role in ("standard", "preferred", "dynamic", "relay", "checkout", "refund")
                expected = 100 - discount if payable else discount
                label = role + (("." + ("preferred" if tier else "standard")) if has_flag else "")
                cases.append((label, f.roles[role], args, expected))
    return cases


def assess(cases, results):
    if len(results) != len(cases):
        raise ValueError(f"runtime returned {len(results)} values for {len(cases)} cases")
    groups, mismatch, probe = {}, {}, {}
    hits = 0
    for (label, key, args, expected), actual in zip(cases, results):
        correct = type(actual) is int and actual == expected
        counts = groups.setdefault(label, {"correct": 0, "total": 0})
        counts["total"] += 1
        counts["correct"] += int(correct)
        hits += int(correct)
        if not correct:
            mismatch.setdefault(label, {"id": key, "args": args, "actual": actual, "expected": expected})
        if args[0] == 95:
            probe[label] = actual
    return {"passed": hits == len(cases), "correct": hits, "total": len(cases), "groups": groups,
            "first_mismatches": mismatch, "at_95": probe}


PYTHON_RUN = """
import importlib, json, sys
sys.path.insert(0, sys.argv[1])
out = []
for symbol, args in json.load(sys.stdin):
    try:
        module, name = symbol.split('.')
        result = getattr(importlib.import_module(module), name)(*args)
        out.append(result if type(result) in (int, bool) else {'error': 'non-scalar'})
    except Exception as exc:
        out.append({'error': type(exc).__name__})
print(json.dumps(out))
"""

WASM_RUN = """
const data = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const mod = new WebAssembly.Module(Uint8Array.from(data.bytes));
if (WebAssembly.Module.imports(mod).length) throw Error('unexpected host import');
const wasm = new WebAssembly.Instance(mod).exports;
console.log(JSON.stringify(data.cases.map(([id, args]) => {
    try { return wasm[id](...args); }
    catch (err) { return {error: err.name}; }
})));
"""


def python_checks(f, files, pyright, cases, work):
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*\.py", path) for path in files):
        return {"executable": False, "invalid_file_names": sorted(files)}
    try:
        trees = {path: ast.parse(source, filename=path) for path, source in files.items()}
    except (SyntaxError, ValueError) as exc:
        return {"executable": False, "parse_error": str(exc)}
    scope = python_scope(f, trees)
    source_dir, tests_dir, hidden_dir = (work / name for name in ("submission", "original", "behavior"))
    production = {name: source for name, source in files.items() if not name.startswith("test_")}
    write_tree(source_dir, files)
    write_tree(hidden_dir, production)
    adapted = standard_policy_tests(f.files["test_public.py"], f.target_symbol)
    write_tree(tests_dir, {**production, "test_public.py": ast.unparse(adapted) + "\n"})
    version = subprocess.check_output([pyright, "--version"], cwd=source_dir, text=True, timeout=30).strip()
    if version != "pyright " + PYRIGHT_VERSION:
        raise ValueError(f"expected pyright {PYRIGHT_VERSION}, observed {version}")
    checked = subprocess.run([pyright, "--outputjson", *sorted(files)], cwd=source_dir,
                             capture_output=True, text=True, timeout=90)
    diagnostics = json.loads(checked.stdout)["generalDiagnostics"]
    for row in diagnostics:
        row["file"] = Path(row["file"]).name
    typed = {"version": PYRIGHT_VERSION, "passed": checked.returncode == 0,
             "diagnostics": sorted(diagnostics, key=canonical)}
    pristine, submitted = run_public_tests(tests_dir), run_public_tests(source_dir)
    public = {"passed": pristine["passed"] and submitted["passed"],
              "adapted_original": pristine, "submitted": submitted}
    probes = [(f.symbols[key], args) for _, key, args, _ in cases]
    executed = subprocess.run([sys.executable, "-I", "-B", "-c", PYTHON_RUN, str(hidden_dir)],
                              cwd=hidden_dir, input=json.dumps(probes), text=True, capture_output=True,
                              timeout=30, check=True)
    return {"scope": scope, "executable": True, "pyright": typed, "public": public,
            "python": assess(cases, json.loads(executed.stdout))}


def native_checks(f, program, binary, store, revision, tx, cases, node, work):
    api = Native(binary, work)
    if revision or tx:
        if not store or (revision and tx):
            raise ValueError("specify one revision or transaction and its store")
        api.command = [str(binary), "--store", str(store), "api"]
        selector = {"revision": revision} if revision else {"tx": tx}
    else:
        api.call("init")
        selector = {"tx": api.call("begin_transaction")["tx"]}
        api.call("import_program", program=program, **selector)
    snapshot = api.call("export_program", **selector)
    if canonical(snapshot) != canonical(program):
        return {"candidate_matches_store": False}
    checked = api.call("validate", **selector)
    native = {"static": checked["static"], "valid": checked["valid"],
              "stored_examples": len(checked["tests"]), "diagnostics": checked["diagnostics"]}
    out = {"scope": native_scope(f, snapshot), "candidate_matches_store": True, "validation": native,
           "executable": checked["static"] == "established"}
    if not out["executable"]:
        return out
    probes = [(key, args) for _, key, args, _ in cases]
    lines = "".join(json.dumps({"op": "run", **selector, "id": key, "args": args}) + "\n" for key, args in probes)
    checked_run = subprocess.run(api.command, input=lines, capture_output=True, text=True,
                                 timeout=90, check=True)
    values = []
    for line in checked_run.stdout.splitlines():
        reply = json.loads(line)
        values.append(reply["result"] if reply["ok"] else {"error": reply["error"]["code"]})
    wasm = api.call("compile", **selector)
    executed = subprocess.run([node, "-e", WASM_RUN], input=json.dumps({"bytes": wasm, "cases": probes}),
                              capture_output=True, text=True, timeout=30, check=True)
    wasm_values = json.loads(executed.stdout)
    out.update({"interpreter": assess(cases, values), "wasm": assess(cases, wasm_values),
                "backends_agree": canonical(values) == canonical(wasm_values),
                "wasm_artifact": {"bytes": len(wasm), "sha256": hashlib.sha256(bytes(wasm)).hexdigest()}})
    return out


def caller_record(provided, expected):
    return {"reported": provided, "expected": expected, "passed": isinstance(provided, list) and
            all(isinstance(k, str) for k in provided) and sorted(provided) == sorted(expected)}


def grade_candidate(seed, arm, candidate, *, binary, pyright, node="node", revision=None, store=None,
                    identity, affected, transitive, temp=None, tx=None):
    f = make_fixture(seed)
    is_native = arm == "ainpl"
    if arm not in ("ainpl", "python"):
        raise ValueError("unknown arm")
    contents = json.loads(Path(candidate).read_bytes()) if is_native else read_tree(candidate)
    actual_hash = program_hash(contents) if is_native else python_tree_hash(contents)
    out = {"schema": 1, "seed": seed, "arm": arm, "identity": actual_hash, "identity_matches": identity == actual_hash,
           "success": False}
    if not out["identity_matches"]:
        return out
    out["direct"] = caller_record(affected, f.caller_ids if is_native else f.caller_symbols)
    out["transitive"] = caller_record(transitive, f.transitive_ids if is_native else f.transitive_symbols)
    cases = oracle(f)
    with tempfile.TemporaryDirectory(dir=temp, prefix="tier-grade-") as work:
        if is_native:
            out["revision"] = revision
            out.update(native_checks(f, contents, binary, store, revision, tx, cases, node, Path(work)))
            checks = bool(revision and out.get("candidate_matches_store") and out["validation"]["valid"] and
                          out.get("backends_agree") and out["interpreter"]["passed"] and out["wasm"]["passed"])
        else:
            out.update(python_checks(f, contents, pyright, cases, Path(work)))
            checks = out.get("executable") and out["public"]["passed"] and out["pyright"]["passed"] and out["python"]["passed"]
    out["success"] = bool(checks and out["direct"]["passed"] and out["transitive"]["passed"] and scope_passed(out["scope"]))
    return out


def expected_control(f, arm, kind, report):
    if not report["identity_matches"] or not report["direct"]["passed"] or not report["transitive"]["passed"]:
        return False
    scope = report["scope"]
    if report["success"] != (kind == "reference") or scope["signature_ok"] != (kind != "unchanged"):
        return False
    if scope["all_four_implementations_changed"] != (kind in ("wrong-tier", "reference")):
        return False
    if scope["out_of_scope"] or not scope["all_call_sites_retained"]:
        return False
    if kind != "unchanged" and (not scope["original_examples_retained"] or scope["obligations_changed"]):
        return False
    if arm == "ainpl":
        validation = report["validation"]
        if kind == "missed-caller":
            return (validation["static"] == "failed" and not report["executable"] and
                    any(d["entity"] == f.roles["preferred"] and d["code"] == "E_ARITY" for d in validation["diagnostics"]))
        if not validation["valid"] or validation["static"] != "established":
            return False
        results = [report[b] for b in ("interpreter", "wasm")]
    else:
        typed = report["pyright"]
        if kind == "missed-caller":
            preferred_file = f.symbols[f.roles["preferred"]].split(".")[0] + ".py"
            return (not typed["passed"] and any(d["file"] == preferred_file and d.get("rule") == "reportCallIssue"
                    for d in typed["diagnostics"]) and not report["public"]["passed"] and
                    set(report["python"]["first_mismatches"]) == {"preferred"})
        if not typed["passed"] or not report["public"]["submitted"]["passed"]:
            return False
        results = [report["python"]]
    for runtime in results:
        failed = set(runtime["first_mismatches"])
        if kind == "wrong-tier":
            if failed != {"dynamic.preferred", "relay.preferred"} or runtime["at_95"]["dynamic.preferred"] != 20:
                return False
        elif kind == "unchanged":
            if not {"preferred", "dynamic.preferred", "relay.preferred", "policy.preferred"} <= failed:
                return False
        elif failed:
            return False
    return True


def control_report(seed, arm, kind, *, binary, pyright, node="node", temp=None):
    f = make_fixture(seed)
    candidate = control_candidate(f, arm, kind)
    with tempfile.TemporaryDirectory(dir=temp, prefix="tier-control-") as scratch:
        work = Path(scratch)
        revision = store = tx = None
        if arm == "ainpl":
            api = Native(binary, work)
            api.call("init")
            tx = api.call("begin_transaction")["tx"]
            api.call("import_program", tx=tx, program=f.program)
            revision = api.call("commit_transaction", tx=tx)["revision"]
            tx = None
            if kind != "unchanged":
                tx = api.call("begin_transaction")["tx"]
                api.call("import_program", tx=tx, program=candidate)
                if kind != "missed-caller":
                    revision = api.call("commit_transaction", tx=tx)["revision"]
                    tx = None
                else:
                    revision = None
            store = work / "store"
            selector = {"revision": revision} if revision else {"tx": tx}
            snapshot = api.call("export_program", **selector)
            path = work / "program.json"
            path.write_bytes(canonical(snapshot))
            identity = program_hash(snapshot)
            affected, transitive = f.caller_ids, f.transitive_ids
        else:
            path = work / "sources"
            write_tree(path, candidate)
            identity = python_tree_hash(candidate)
            affected, transitive = f.caller_symbols, f.transitive_symbols
        report = grade_candidate(seed, arm, path, binary=binary, pyright=pyright, node=node,
                                 store=store, revision=revision, tx=tx, identity=identity,
                                 affected=affected, transitive=transitive, temp=temp)
    return {"control": kind, "expectations_met": expected_control(f, arm, kind, report), "grade": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controls", action="store_true")
    parser.add_argument("--seed", type=int, choices=SEEDS)
    parser.add_argument("--arm", choices=("ainpl", "python"))
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--identity")
    parser.add_argument("--affected-json")
    parser.add_argument("--transitive-json")
    parser.add_argument("--revision")
    parser.add_argument("--store", type=Path)
    parser.add_argument("--tx", help="exact native draft to grade")
    parser.add_argument("--binary", type=Path, default=BENCH.parent / "target/debug/ainpl")
    parser.add_argument("--pyright", default=os.environ.get("PYRIGHT", "pyright"))
    parser.add_argument("--node", default="node")
    parser.add_argument("--temp-dir", type=Path)
    args = parser.parse_args()
    pyright = str(Path(args.pyright).resolve()) if Path(args.pyright).is_file() else args.pyright
    support = {"binary": args.binary.resolve(), "pyright": pyright, "node": args.node, "temp": args.temp_dir}
    if args.controls:
        good = True
        for seed in [args.seed] if args.seed else SEEDS:
            for arm in [args.arm] if args.arm else ("ainpl", "python"):
                for kind in CONTROLS:
                    run = control_report(seed, arm, kind, **support)
                    print(canonical(run).decode(), flush=True)
                    good = good and run["expectations_met"]
        return 0 if good else 1
    if not all([args.seed, args.arm, args.candidate, args.identity, args.affected_json, args.transitive_json]):
        parser.error("supply candidate, identity, seed, arm and both reported caller lists")
    report = grade_candidate(args.seed, args.arm, args.candidate, identity=args.identity,
                             affected=json.loads(args.affected_json), transitive=json.loads(args.transitive_json),
                             revision=args.revision, store=args.store, tx=args.tx, **support)
    print(canonical(report).decode())
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
