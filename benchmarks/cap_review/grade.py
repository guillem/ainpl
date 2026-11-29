#!/usr/bin/env python3
"""Replay the exact submitted candidate and grade the independent cap-review obligations."""

import argparse
import ast
import copy
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from .fixture import (BENCH, SEEDS, canonical, control_candidate, make_fixture, program_hash,
                          python_tree_hash, read_tree, write_tree)
else:
    from fixture import (BENCH, SEEDS, canonical, control_candidate, make_fixture, program_hash,
                         python_tree_hash, read_tree, write_tree)

from adapters import Native

ROOT = BENCH.parent
PYRIGHT_VERSION = "1.1.408"


def oracle(f):
    """Expected values derive only from channel requirements and independent inputs."""
    rng = random.Random(f.seed ^ 0xCA91)
    points = [-2147483648, -99, -1, 0, 1, 35, 79, 80, 81, 94, 95, 99, 100, 101, 2147483647]
    points.extend(rng.sample(range(-60, 165), 9))
    vectors = []
    for channel, keys in f.channels.items():
        cap = 100 if channel == "checkout" else 80
        for x in points:
            discount = max(0, min(cap, x))
            vectors.append((channel + "_policy", f.policies[channel], x, discount))
            vectors.extend((channel + "_payable", key, x, 100 - discount) for key in keys)
    for key, name in sorted(f.symbols.items()):
        if name.startswith("reporting."):
            cap = int(name.rsplit("_", 1)[1]) % 57 + 1
            vectors.extend(("reporting", key, x, min(cap, max(0, x))) for x in points)
    return vectors


def assess(vectors, values):
    groups, first, probe = {}, {}, {}
    if len(values) != len(vectors):
        return {"passed": False, "error": "incomplete runtime output"}
    for (group, key, x, expected), actual in zip(vectors, values):
        match = type(actual) is int and actual == expected
        counts = groups.setdefault(group, {"correct": 0, "total": 0})
        counts["correct"] += int(match)
        counts["total"] += 1
        if not match:
            first.setdefault(group, {"id": key, "input": x, "expected": expected, "actual": actual})
        if x == 95 and group == "wholesale_payable":
            probe[key] = actual
    return {"passed": not first, "groups": groups, "first_mismatches": first, "wholesale_payable_at_95": probe}


def subsequence(original, candidate):
    it = iter(candidate)
    return all(any(value == v for v in it) for value in original)


def native_scope(f, candidate):
    base = f.program
    bad = []
    if {k:v for k,v in candidate.items() if k != "functions"} != {k:v for k,v in base.items() if k != "functions"}:
        bad.append("module_or_type_declarations")
    fns = candidate["functions"]
    if set(fns) != set(base["functions"]):
        bad.append("function_set")
    retained = True
    added_tests = 0
    changed = []
    for key in sorted(set(fns) & set(base["functions"])):
        a, b = base["functions"][key], fns[key]
        if a["body"] != b["body"]:
            changed.append(key)
            if key != f.target_id:
                bad.append(key + ".body")
        if {k:v for k,v in a.items() if k not in ("body","tests")} != {k:v for k,v in b.items() if k not in ("body","tests")}:
            bad.append(key + ".declaration")
        # Encode each test to avoid Python's True == 1 equivalence.
        before = list(map(canonical, a.get("tests", [])))
        after = list(map(canonical, b.get("tests", [])))
        if not subsequence(before, after):
            retained = False
            bad.append(key + ".tests")
        else:
            added_tests += len(after) - len(before)
    return {"allowed_changes_only": not bad, "original_examples": retained, "target_changed": f.target_id in changed,
            "added_examples": added_tests, "out_of_scope": sorted(bad)}


def dump(nodes):
    return [ast.dump(n) for n in nodes]


def test_scope(original, candidate):
    """Check original unittest declarations and assertions independently from extra test code."""
    def names(nodes):
        return {n.name for n in nodes if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))}

    def count_tests(tree):
        return sum(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test")
                   for n in ast.walk(tree))

    def preserved(old, new):
        required = names(old)
        for name in required:
            if sum(getattr(n, "name", None) == name for n in new) != 1:
                return False
        normalized = []
        for node in copy.deepcopy(new):
            ref = next((v for v in old if type(v) is type(node) and getattr(v,"name",None) is not None
                        and v.name == getattr(node,"name",None)), None)
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ref:
                if not preserved(ref.body, node.body):
                    return False
                node.body = ref.body
            normalized.append(node)
        return subsequence(dump(old), dump(normalized))

    return preserved(original.body, candidate.body), max(0, count_tests(candidate) - count_tests(original))


def returns_from_function(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
        return False
    return isinstance(node, ast.Return) or any(returns_from_function(child) for child in ast.iter_child_nodes(node))


def python_scope(f, trees):
    bad, changed, kept, added = [], False, True, 0
    target_name = f.target_symbol.split(".")[1]
    for name, source in f.files.items():
        if name not in trees:
            bad.append(name + ":missing")
            if name == "test_public.py":
                kept = False
            continue
        base, actual = ast.parse(source), copy.deepcopy(trees[name])
        if name == "test_public.py":
            kept, count = test_scope(base, actual)
            added += count
            if not kept:
                bad.append(name + ":original_tests")
            continue
        if name == f.target_file:
            ref, = [n for n in base.body if isinstance(n, ast.FunctionDef) and n.name == target_name]
            matches = [n for n in actual.body if isinstance(n, ast.FunctionDef) and n.name == target_name]
            if len(matches) == 1:
                cand = matches[0]
                changed = dump(ref.body) != dump(cand.body)
                # Original postconditions and return must run after the candidate computation.
                suffix = ref.body[1:]
                prefix = cand.body[:-len(suffix)]
                if dump(cand.body[-len(suffix):]) != dump(suffix) or any(returns_from_function(n) for n in prefix):
                    bad.append(f.target_symbol + ":contract_or_return")
                cand.body = ref.body
        if ast.dump(base) != ast.dump(actual):
            bad.append(name + ":existing_code")
    for name in sorted(set(trees) - set(f.files)):
        if not re.fullmatch(r"test_[a-zA-Z0-9_]+\.py", name):
            bad.append(name + ":unexpected_file")
        else:
            valid, count = test_scope(ast.parse(""), trees[name])
            if not valid or count == 0:
                bad.append(name + ":expected_additional_tests")
            else:
                added += count
    return {"allowed_changes_only": not bad, "original_examples": kept, "target_changed": changed,
            "added_examples": added, "out_of_scope": sorted(bad)}


PYTHON_RUN = """
import importlib, json, sys
sys.path.insert(0,sys.argv[1])
out=[]
for name,x in json.load(sys.stdin):
    try:
        mod,fn=name.split('.')
        value=getattr(importlib.import_module(mod),fn)(x)
        out.append(value if type(value) in (int,bool) else {'error':'non-scalar'})
    except Exception as exc:
        out.append({'error':type(exc).__name__})
print(json.dumps(out))
"""
WASM_RUN = """
const fs=require('node:fs');
const data=JSON.parse(fs.readFileSync(0,'utf8'));
const mod=new WebAssembly.Module(new Uint8Array(data.bytes));
if(WebAssembly.Module.imports(mod).length) throw new Error('unexpected module import');
const inst=new WebAssembly.Instance(mod);
console.log(JSON.stringify(data.cases.map(([id,x])=>{
  try { return inst.exports[id](x); } catch(e) { return {error:e.name}; }
})));
"""


def run_public_tests(root):
    runner = """
import sys, unittest
sys.path.insert(0, sys.argv[1])
suite = unittest.defaultTestLoader.discover(sys.argv[1], pattern='test_*.py')
run = unittest.TextTestRunner(verbosity=0).run(suite)
print(run.testsRun)
sys.exit(0 if run.wasSuccessful() and run.testsRun else 1)
"""
    try:
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", runner, str(root)],
                              cwd=root, text=True, capture_output=True, timeout=20)
    except subprocess.TimeoutExpired:
        return {"passed": False, "error": "public tests timed out"}
    lines = proc.stdout.strip().splitlines()
    count = int(lines[-1]) if lines and lines[-1].isdigit() else 0
    return {"passed": proc.returncode == 0 and count > 0, "unittest_cases": count}


def actual_python(f, files, pyright, vectors, temp):
    names = sorted(files)
    bad_names = [n for n in names if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*\.py", n)]
    if bad_names:
        return {"scope": {"allowed_changes_only": False, "original_examples": False, "target_changed": False,
                          "added_examples": 0, "out_of_scope": bad_names}, "executable": False}
    try:
        trees = {name: ast.parse(files[name], filename=name) for name in names}
    except (SyntaxError, UnicodeError, ValueError) as exc:
        return {"executable": False, "syntax_error": {"file": getattr(exc,"filename",None),
                "line": getattr(exc,"lineno",None), "reason": getattr(exc,"msg",type(exc).__name__)}}
    scope = python_scope(f, trees)
    with tempfile.TemporaryDirectory(dir=temp, prefix="cap-replay-") as scratch:
        root = Path(scratch) / "submitted"
        original = Path(scratch) / "original_tests"
        heldout = Path(scratch) / "heldout"
        production = {name:data for name,data in files.items() if not name.startswith("test_")}
        write_tree(original, {**production, "test_public.py": f.files["test_public.py"]})
        write_tree(root, files)
        write_tree(heldout, production)
        version = subprocess.check_output([pyright, "--version"], cwd=root, text=True, timeout=30).strip()
        if version != "pyright " + PYRIGHT_VERSION:
            raise ValueError(f"expected pyright {PYRIGHT_VERSION}, found {version}")
        typed = subprocess.run([pyright, "--outputjson", *names], cwd=root, text=True, capture_output=True, timeout=90)
        t = json.loads(typed.stdout)
        errors = [{"file":Path(d["file"]).name, "rule":d.get("rule"), "range":d.get("range")}
                  for d in t.get("generalDiagnostics", []) if d["severity"] == "error"]
        original_tests = run_public_tests(original)
        submitted_tests = run_public_tests(root)
        public = {"passed": original_tests["passed"] and submitted_tests["passed"],
                  "original_suite": original_tests, "submitted_suite": submitted_tests}
        typed_result = {"version": PYRIGHT_VERSION, "passed": typed.returncode == 0 and not errors,
                        "errors": sorted(errors, key=canonical)}
        results = {"scope": scope, "pyright": typed_result, "public": public}
        cases = [(f.symbols[key],x) for _,key,x,_ in vectors]
        try:
            hidden = subprocess.run([sys.executable, "-I", "-B", "-c", PYTHON_RUN, str(heldout)], cwd=heldout,
                                    input=json.dumps(cases), text=True, capture_output=True, timeout=20)
            values = json.loads(hidden.stdout.strip().splitlines()[-1]) if hidden.returncode == 0 else None
        except (subprocess.TimeoutExpired, json.JSONDecodeError, IndexError):
            values = None
        if not isinstance(values, list):
            return {**results, "executable": False, "execution_error": "candidate CPython run failed"}
        return {**results, "executable": True, "python": assess(vectors, values)}


def actual_ainpl(f, binary, store, revision, candidate, node, vectors):
    api = Native(binary, Path(store).parent)
    api.command = [str(binary), "--store", str(store), "api"]
    actual = api.call("export_program", revision=revision)
    if canonical(actual) != canonical(candidate):
        return {"exact_revision":False}
    scope = native_scope(f, actual)
    validated = api.call("validate", revision=revision)
    public = {"passed":validated["valid"], "stored_examples":len(validated["tests"]),
              "diagnostics":[{k:d[k] for k in ("code","entity","location") if k in d}
                             for d in validated["diagnostics"]]}
    if not validated["valid"]:
        return {"exact_revision":True,"scope":scope,"public":public,"executable":False}
    cases=[(key,x) for _,key,x,_ in vectors]
    # Use one JSONL session and retain individual interpreter failure outcomes, e.g. a contract trap.
    requests = "".join(json.dumps({"op":"run","revision":revision,"id":key,"args":[x]})+"\n" for key,x in cases)
    done = subprocess.run(api.command, input=requests, text=True, capture_output=True, timeout=90, check=True)
    outputs = []
    for line in done.stdout.splitlines():
        reply=json.loads(line)
        outputs.append(reply["result"] if reply["ok"] else {"error":reply["error"]["code"]})
    wasm = api.call("compile", revision=revision)
    js = subprocess.run([node,"-e",WASM_RUN], input=json.dumps({"bytes":wasm,"cases":cases}),
                        text=True,capture_output=True,timeout=30,check=True)
    wasm_outputs = json.loads(js.stdout)
    return {"exact_revision":True,"scope":scope,"executable":True,"public":public,
            "interpreter":assess(vectors,outputs),"wasm":assess(vectors,wasm_outputs),
            "backends_agree":canonical(outputs)==canonical(wasm_outputs)}


def grade(seed, arm, candidate, identity, affected, *, binary, pyright=None, node="node", store=None, revision=None, temp=None):
    fixture = make_fixture(seed)
    if arm == "ainpl":
        if not store or not revision:
            raise ValueError("native replay requires the source store and exact finished revision")
        content = json.loads(Path(candidate).read_bytes())
        got = program_hash(content)
    else:
        content = read_tree(candidate)
        got = python_tree_hash(content)
    report = {"schema":1, "seed":seed, "arm":arm, "identity":got, "success":False, "identity_matches":got==identity}
    if arm == "ainpl":
        report["revision"]=revision
    if got != identity:
        return report
    expected = fixture.caller_ids if arm=="ainpl" else fixture.caller_symbols
    caller_ok = isinstance(affected,list) and all(type(x) is str for x in affected) and sorted(affected)==expected
    report["caller_report"] = {"passed":caller_ok,"expected":expected,"reported":affected}
    vectors=oracle(fixture)
    if arm=="ainpl":
        data=actual_ainpl(fixture,binary,store,revision,content,node,vectors)
        correct=(data.get("exact_revision") and data.get("backends_agree") and
                 data.get("interpreter",{}).get("passed") and data.get("wasm",{}).get("passed"))
    else:
        data=actual_python(fixture,content,pyright,vectors,temp)
        correct=data.get("python",{}).get("passed") and data.get("pyright",{}).get("passed")
    report.update(data)
    scope=data.get("scope",{})
    report["success"]=bool(caller_ok and correct and data.get("public",{}).get("passed") and
                           scope.get("target_changed") and scope.get("allowed_changes_only") and scope.get("original_examples"))
    return report


def control_report(seed, arm, control, *, binary, pyright, node, temp):
    f = make_fixture(seed)
    with tempfile.TemporaryDirectory(prefix="cap-control-", dir=temp) as scratch:
        root = Path(scratch)
        candidate = control_candidate(f, arm, control)
        store = revision = None
        if arm == "ainpl":
            api = Native(binary, root)
            api.call("init")
            revision = None
            programs = [f.program] + ([candidate] if control != "unchanged" else [])
            for program in programs:
                tx = api.call("begin_transaction")["tx"]
                api.call("import_program", tx=tx, program=program)
                revision = api.call("commit_transaction", tx=tx)["revision"]
            store = root / "store"
            candidate = api.call("export_program", revision=revision)
            identity = program_hash(candidate)
            path = root / "program.json"
            path.write_bytes(canonical(candidate))
            affected = f.caller_ids
        else:
            identity = python_tree_hash(candidate)
            path = root / "sources"
            write_tree(path, candidate)
            affected = f.caller_symbols
        report = grade(seed, arm, path, identity, affected, binary=binary, pyright=pyright,
                       node=node, store=store, revision=revision, temp=temp)

    expected_failures = set()
    if control != "reference":
        expected_failures.update(("wholesale_policy", "wholesale_payable"))
    if control == "wrong-target":
        expected_failures.update(("checkout_policy", "checkout_payable"))
    checks = [report["identity_matches"], report["caller_report"]["passed"], report.get("executable"),
              report.get("public", {}).get("passed"), report["scope"]["original_examples"],
              report["scope"]["allowed_changes_only"] == (control != "wrong-target"),
              report["scope"]["target_changed"] == (control == "reference"),
              report["success"] == (control == "reference")]
    if arm == "ainpl":
        checks.extend([report["exact_revision"], report["backends_agree"]])
    else:
        checks.append(report["pyright"]["passed"])
    for backend in ("interpreter", "wasm") if arm == "ainpl" else ("python",):
        checks.append(set(report[backend]["first_mismatches"]) == expected_failures)
        probes = report[backend]["wholesale_payable_at_95"]
        checks.append(set(probes) == set(f.caller_ids) and
                      set(probes.values()) == ({20} if control == "reference" else {5}))
    return {"control": control, "control_expectations_met": all(checks), "grade": report}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controls", action="store_true", help="exercise reference and negative controls as JSONL")
    parser.add_argument("--seed", type=int, choices=SEEDS)
    parser.add_argument("--arm", choices=("ainpl", "python"))
    parser.add_argument("--candidate", type=Path, help="exported program.json or Python sources directory")
    parser.add_argument("--identity", help="expected program_hash or python_tree_hash of finished candidate")
    parser.add_argument("--affected-json", help="JSON array of reported direct production callers")
    parser.add_argument("--store", type=Path, help="native store containing the immutable candidate revision")
    parser.add_argument("--revision", help="exact finished native revision")
    parser.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    parser.add_argument("--pyright", default=os.environ.get("CAP_REVIEW_PYRIGHT") or shutil.which("pyright"))
    parser.add_argument("--node", default="node")
    parser.add_argument("--temp-dir", type=Path, default=os.environ.get("TMPDIR"))
    args = parser.parse_args()
    if args.arm != "ainpl" and not args.pyright:
        parser.error(f"--pyright or CAP_REVIEW_PYRIGHT must name pyright {PYRIGHT_VERSION}")
    support = {"binary": args.binary.resolve(), "pyright": args.pyright,
               "node": args.node, "temp": args.temp_dir}
    if args.controls:
        ok = True
        for seed in [args.seed] if args.seed else SEEDS:
            for arm in [args.arm] if args.arm else ("ainpl", "python"):
                for kind in ("unchanged", "wrong-target", "reference"):
                    row = control_report(seed, arm, kind, **support)
                    print(canonical(row).decode(), flush=True)
                    ok = ok and row["control_expectations_met"]
        return 0 if ok else 1
    if (not all([args.seed, args.arm, args.candidate, args.identity, args.affected_json]) or
            (args.arm == "ainpl" and not (args.store and args.revision))):
        parser.error("replay requires seed, arm, candidate, identity, affected-json and (for ainpl) store and revision")
    row = grade(args.seed, args.arm, args.candidate, args.identity, json.loads(args.affected_json),
                store=args.store, revision=args.revision, **support)
    print(canonical(row).decode())
    return 0 if row["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
