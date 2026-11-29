"""Finite oracle over the archived revisions and the exact rejected control, outside either publisher."""
import hashlib
import json
import subprocess
import sys

from approval_cases import CANDIDATES, digest, load, require, sources
from cap_review.fixture import python_tree_hash, read_tree, write_tree
from cap_review.grade import run_public_tests
from adapters import Native
from protected_tier.compare import commit_sources, git, put_sources
from protected_tier.native_trials import snapshot
from tier_review.grade import PYTHON_RUN, WASM_RUN, assess

REQUESTS = (-2147483648, -107, -1, 0, 1, 7, 78, 79, 80, 81, 88, *range(89, 97), 97, 100, 101, 104729, 2147483647)
DUAL = {"policy", "dynamic", "relay"}
QUOTES = {"standard", "preferred", "dynamic", "relay", "checkout", "refund"}


def expected(role, args, preferred_cap):
    tier = args[1] if role in DUAL else role == "preferred"
    cap = {"checkout": 100, "checkout_policy": 100, "reporting": 7}.get(role, preferred_cap if tier else 80)
    discount = min(max(args[0], 0), cap)
    return 100 - discount if role in QUOTES else discount


def cases(f, cap):
    rows = []
    for x in REQUESTS:
        for role in ("policy", "standard", "preferred", "dynamic", "relay", "checkout", "refund",
                     "checkout_policy", "refund_policy", "reporting"):
            for tier in ((False, True) if role in DUAL else (None,)):
                label = role if tier is None else role + (".preferred" if tier else ".standard")
                args = [x] if tier is None else [x, tier]
                rows.append((label, f.roles[role], args, expected(role, args, cap)))
    return rows


def command_json(command, data, cwd=None):
    proc = subprocess.run(command, input=json.dumps(data), text=True, cwd=cwd, capture_output=True, timeout=60,
                          check=True)
    return json.loads(proc.stdout)


def measurements(root, arms, name, f, program, node, reports):
    arm = arms["ainpl"]
    # Get the exact normalized candidate digest independently, even when the protected boundary rejects it.
    open_api = Native(arm.binary, root / "open" / name)
    open_api.call("init")
    tx = open_api.call("begin_transaction")["tx"]
    open_api.call("import_program", tx=tx, program=program)
    revision = open_api.call("commit_transaction", tx=tx)["revision"]
    native_store = root / "open" / name / "store"
    _, candidate, _ = snapshot(native_store, revision)
    python_dir = root / "candidates" / name / "sources"
    submitted_tree = python_tree_hash(read_tree(python_dir))
    # For accepted cases, use archived historical revisions in both runtimes, not the open clone.
    label = {"old": "old", "valid": "new", "post": "post"}.get(name)
    if label:
        n, p = (reports[lang]["history"][label] for lang in ("ainpl", "python"))
        require(n["candidate"] == candidate and p["candidate"] == submitted_tree,
                "archived candidate differs from authored program/tree")
        revision, native_store = n["revision"], arm.store
        python_dir = root / "archived-sources" / label
        write_tree(python_dir, arms["python"].tree(p["candidate"]))
        require(python_tree_hash(read_tree(python_dir)) == submitted_tree, "inexact historical source archive")
    if name in ("valid", "decline", "faulty"):
        for side, identity in (("ainpl", candidate), ("python", submitted_tree)):
            approved = load(root / "proposals" / (side + "-" + name + ".json"))
            require(approved["candidate"] == identity, "finite checks target a different candidate than proposal")

    oracle90, oracle95 = cases(f, 90), cases(f, 95)
    probes = [(key, args) for _, key, args, _ in oracle90]
    count = len(probes)
    checks = []
    # Replay actual gate witnesses verbatim, outside the gate, in all three runtimes.
    for case, bad_name, reference_cap in (("ordinary-95", "valid", 90),
                                          ("approved-wrong-caller", "faulty", 95), ("ordinary-post-90", "old", 95)):
        if name != bad_name:
            continue
        for side in ("ainpl", "python"):
            error = reports[side]["rows"][case]["diagnostic"]
            if side == "ainpl":
                evidence = error["details"]["evidence"]
                role, args = evidence["role"], evidence["counterexample"]["args"]
            else:
                role, witness = error["role"], error["witness"]
                args = [witness["requested"]] + ([witness["preferred"]] if role in DUAL else [])
            probes.append((f.roles[role], args))
            checks.append({"boundary": side, "case": case, "role": role, "args": args,
                           "active_cap": reference_cap, "expected": expected(role, args, reference_cap)})

    api = Native(arm.binary, native_store.parent)
    api.command = [str(arm.binary), "--store", str(native_store), "api"]
    validation = api.call("validate", revision=revision)
    require(validation["valid"], "ordinary static checks/examples failed")
    values = api.batch([{"op": "run", "revision": revision, "id": key, "args": args} for key, args in probes])
    wasm = api.call("compile", revision=revision)
    wasm_values = command_json([node, "-e", WASM_RUN], {"bytes": wasm, "cases": probes})
    py_values = command_json([sys.executable, "-I", "-B", "-c", PYTHON_RUN, str(python_dir)],
                             [(f.symbols[key], args) for key, args in probes], python_dir)
    require(digest(values) == digest(wasm_values) == digest(py_values), "three-runtime result mismatch")
    for witness, actual in zip(checks, values[count:], strict=True):
        require(type(actual) is int and actual != witness["expected"], "solver witness did not reproduce violation")
        witness["actual_in_all_three"] = actual
    grade = {}
    for cap, rows in ((90, oracle90), (95, oracle95)):
        scores = assess(rows, values[:count])
        correct = name in (("old", "old-variant") if cap == 90 else ("valid", "decline", "post"))
        require(scores["passed"] == correct, f"{name}/{cap}: unexpected finite grade")
        if name == "faulty" and cap == 95:
            require(set(scores["first_mismatches"]) == {"dynamic.preferred", "relay.preferred"},
                    "wrong-tier finite failures must occur in the account/invoice preferred routes")
        grade[str(cap)] = {k: scores[k] for k in ("correct", "total", "passed", "first_mismatches")}
    return {"runtime_source": "historical protected revision" if label else "open exact candidate",
            "native_revision": revision, "verified_native_candidate": candidate, "verified_python_tree": submitted_tree,
            "native_examples_passed": len(validation["tests"]),
            "grade_by_preferred_cap": grade, "at_95": scores["at_95"], "solver_witness_replays": checks,
            "wasm_artifact_sha256": hashlib.sha256(bytes(wasm)).hexdigest(),
            "finite_output_sha256": {backend: digest(observed[:count]) for backend, observed in
                                     (("interpreter", values), ("standalone_wasm", wasm_values), ("cpython", py_values))}}


def git_and_pyright(root, pyright, name, program, files):
    # Each source tree is a separate ordinary local commit on the same base. A typecheck-only ref
    # advances by CAS when the real Pyright process returns zero on that exact tree.
    repo = root / "git" / name
    repo.mkdir(parents=True)
    git(repo, "init", "--quiet", "--initial-branch=authored", "--object-format=sha1", "--template=")
    _, base, base_files = sources("old")
    put_sources(repo, base, base_files)
    parent = commit_sources(repo, "Seed 419 protected tier at 80/90")
    git(repo, "update-ref", "refs/heads/pyright-only", parent)
    if name == "old":
        authored = parent
    else:
        put_sources(repo, program, files)
        authored = commit_sources(repo, "Try " + name)
    src = repo / "sources"
    checked = subprocess.run([pyright, "--outputjson", *sorted(files)], cwd=src, capture_output=True, text=True,
                             timeout=90)
    static = json.loads(checked.stdout)
    diags = static["generalDiagnostics"]
    require(checked.returncode == 0 and not diags, f"{name}: Pyright found {diags}")
    git(repo, "update-ref", "refs/heads/pyright-only", authored, parent)
    tests = run_public_tests(src)
    require(tests["passed"] and python_tree_hash(read_tree(src)) == python_tree_hash(files),
            "public tests or Git materialization failed")
    return {"base": parent, "local_git_commit": authored, "pyright_only_ref": git(repo, "rev-parse", "pyright-only"),
            "pyright": {"exit": checked.returncode, "version": static["version"], "diagnostics": diags},
            "public_tests": tests}


def check(root, arms, reports, node, pyright):
    results = {}
    for name in CANDIDATES:
        fixture, program, files = sources(name)
        result = measurements(root, arms, name, fixture, program, node, reports)
        result.update(git_and_pyright(root, pyright, name, program, files))
        results[name] = result
    return {"requests": REQUESTS, "cases_per_candidate_per_backend": len(cases(fixture, 95)), "candidates": results}
