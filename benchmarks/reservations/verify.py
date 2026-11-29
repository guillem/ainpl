"""Reconstruct both reservation services and run their offline acceptance checks."""

import _sqlite3
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = Path("examples/reservations")
BASE = "e3d0371069906e55c1ac3708c4976339fd24f213"
INITIAL = "5d76e6292f1704efdef662265e0631496a770545"
ARMS = ("ainpl", "python")
PY = [sys.executable, "-B"]


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def run(args, *, cwd=ROOT, expected=0):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=180)
    require(result.returncode == expected,
            f"{args} exited {result.returncode} (expected {expected})\n{result.stdout}{result.stderr}")
    return result


def git(*args):
    return run(["git", *args]).stdout.strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def portable_identity(phase):
    code = {name: sha for name, sha in phase["source_sha256"].items() if Path(name).suffix != ".md"}
    return {"source_sha256": code, "build": phase["build"]}


def compiler(binary):
    scope = ["--", "src", "Cargo.toml", "Cargo.lock"]
    checks = [
        ("diff", "--name-status", BASE, "HEAD"),
        ("diff", "--cached", "--name-status", "HEAD"),
        ("diff", "--name-status"),
        ("ls-files", "--others"),
    ]
    for command in checks:
        changes = git(*command, *scope)
        require(not changes, f"Compiler scope differs ({' '.join(command)}):\n{changes}")
    return {
        "baseline": BASE, "checkout": git("rev-parse", "HEAD"),
        "src_tree": git("rev-parse", BASE + ":src"),
        "cargo_toml_sha256": digest(ROOT / "Cargo.toml"), "lock_sha256": digest(ROOT / "Cargo.lock"),
        "package_version": re.search(r'^version = "(.*?)"$', (ROOT / "Cargo.toml").read_text(), re.M)[1],
        "binary_sha256": digest(binary),
    }


def snapshot(out, rule):
    source = out / rule / "source"
    source.mkdir(parents=True)
    if rule == "initial":
        names = git("ls-tree", "-r", "--name-only", INITIAL, "--", APP).splitlines()
    else:
        names = git("ls-files", "--cached", "--others", "--exclude-standard", "--", APP).splitlines()
    hashes = {}
    for name in sorted(names):
        relative = Path(name).relative_to(APP)
        path = source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if rule == "initial":
            path.write_bytes(subprocess.check_output(["git", "show", f"{INITIAL}:{name}"], cwd=ROOT))
        else:
            shutil.copyfile(ROOT / name, path)
        hashes[relative.as_posix()] = digest(path)
    return hashes


def grade(source, wasm, out, rule, case="all", expected=0):
    run([*PY, HERE / "replay.py", "--service", source / "service.py", "--wasm", wasm,
         "--out", out, "--rule", rule, "--case", case], expected=expected)
    result = json.loads((out / "results.json").read_text())
    require(result["rule"] == rule and result["case"] == case and result["same_schema"]
            and result["service_sha256"] == digest(source / "service.py")
            and result["wasm_sha256"] == digest(wasm) and result["sqlite_version"] == sqlite3.sqlite_version
            and set(result["arms"]) == set(ARMS), "Grader ran different inputs or schemas")
    require(result["passed"] == (expected == 0)
            and all(r["passed"] == (expected == 0) for r in result["arms"].values()),
            "Unexpected grading outcomes; inspect " + str(out / "results.json"))
    return result["arms"]


def phase(out, rule, binary, pyright, hashes):
    root = out / rule
    source = root / "source"
    wasm = root / "policy.wasm"
    build = [*PY, source / "build.py", "--binary", binary, "--policy", source / "policy.json", "--out"]
    compiled = json.loads(run([*build, wasm]).stdout)
    repeat = root / "rebuild.wasm"
    require(json.loads(run([*build, repeat]).stdout) == compiled
            and digest(repeat) == digest(wasm) == compiled["wasm_sha256"]
            and compiled["source_sha256"] == hashes["policy.json"], "Builds differ")
    # Repository examples are checked on import; replay their expected results in standalone Wasm too.
    examples = 0
    for identity, function in json.loads((source / "policy.json").read_text())["functions"].items():
        for test in function["tests"]:
            args = [str(int(value)) for value in test["args"]]
            actual = run(["node", source / "invoke.mjs", wasm, identity, *args])
            require(int(actual.stdout) == test["expected"], f"{rule}: {identity}: {test['name']}")
            examples += 1
    files = sorted(source.rglob("*.py"))
    diagnostics = json.loads(run([pyright, "--outputjson", "--pythonpath", sys.executable, *files],
                                 cwd=source).stdout)
    save(root / "pyright.json", diagnostics)
    summary = diagnostics["summary"]
    require(summary["filesAnalyzed"] >= len(files) and summary["errorCount"] == 0, "Pyright failed")
    tests = run([*PY, "-m", "unittest", "discover", "-v", "-s", source, "-p", "test*.py"], cwd=source)
    (root / "unittest.txt").write_text(tests.stdout + tests.stderr)
    count = re.search(r"Ran ([1-9][0-9]*) tests?", tests.stderr)
    require(count and examples, "Expected nonempty policy unit tests in both arms")
    arms = grade(source, wasm, root / "grading", rule)
    return {"source_sha256": hashes, "build": compiled, "identical_rebuild": True,
            "wasm_examples_passed": examples, "python_unit_tests_passed": int(count[1]),
            "pyright": {key: summary[key] for key in ("filesAnalyzed", "errorCount", "warningCount")},
            "grading": {arm: {"passed": r["passed"], "observations": len(r["steps"])} for arm, r in arms.items()},
            "grading_file": f"{rule}/grading/results.json"}


def staged(out):
    arms = grade(out / "initial/source", out / "initial/policy.wasm", out / "staged",
                 "confirmed", "owner-confirmation", expected=1)
    request = json.loads((HERE / "workload.json").read_text())["confirmation_control"]
    findings = {}
    for arm, report in arms.items():
        observed = report["steps"][-1]
        require(observed["step"] == "owner_cancel_without_confirmation"
                and observed["command"] == ["cancel", *request]
                and observed["exit"] == observed["expected_exit"] == 0
                and observed["reply"] == {"status": "cancelled", "owner": None}
                and observed["rows"] == [] and observed["expected_rows"] == [request]
                and observed["expected_reply"] == {"status": "confirmation_required", "owner": request[2]},
                f"{arm}: staged control did not expose the expected cancellation fault")
        findings[arm] = observed
    return findings


def backend_rollback(out):
    root = out / "backend-failure"
    source = out / "confirmed/source"
    broken = root / "source"
    shutil.copytree(source, broken, ignore=shutil.ignore_patterns("python_policy.py"))
    evidence = {}
    request = ["book", "941", "36", "133"]
    for arm in ARMS:
        db = root / f"{arm}.sqlite3"

        def service(module_dir, wasm, command, code, status, owner):
            result = run([*PY, module_dir / "service.py", "--arm", arm, "--db", db,
                          "--wasm", wasm, "--trace", *command], cwd=module_dir, expected=code)
            body = json.loads(result.stdout)
            require(body == {"status": status, "owner": owner}, f"{arm}: unexpected reply {body}")
            return [json.loads(line) for line in result.stderr.splitlines()]

        wasm = out / "confirmed/policy.wasm"
        service(source, wasm, ["init"], 0, "ready", None)
        trace = service(broken, root / "missing.wasm", request, 1, "policy_error", None)
        require(any(t["event"] == "policy_failure" for t in trace), "Expected real policy error")
        with closing(sqlite3.connect(db)) as reader:
            before = reader.execute("SELECT performance,seat,owner FROM reservations").fetchall()
        require(before == [], f"{arm}: failed backend left an active reservation")
        service(source, wasm, request, 0, "booked", 133)
        with closing(sqlite3.connect(db)) as reader:
            after = reader.execute("SELECT performance,seat,owner FROM reservations").fetchall()
        require(after == [(941, 36, 133)], f"{arm}: restored backend failed to persist booking")
        evidence[arm] = {"missing": "policy.wasm" if arm == "ainpl" else "python_policy.py",
                         "error_exit": 1, "error_reply": "policy_error", "error_trace": trace,
                         "rows_after_failure": before, "retry_reply": "booked", "rows_after_retry": after}
    return evidence


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="new or empty output directory")
    cli.add_argument("--binary", type=Path, required=True)
    cli.add_argument("--pyright", required=True)
    args = cli.parse_args()
    binary = args.binary.resolve(strict=True)
    pyright = shutil.which(args.pyright)
    if not pyright:
        cli.error("--pyright must identify an installed Pyright CLI")
    pyright = Path(pyright).resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        cli.error("--out must be a new or empty directory")
    (out / "tmp").mkdir()
    os.environ.update(TMPDIR=str(out / "tmp"), PYTHONDONTWRITEBYTECODE="1")
    with closing(sqlite3.connect(":memory:")) as db:
        sqlite_source = db.execute("SELECT sqlite_source_id()").fetchone()[0]
    report = {
        "compiler": compiler(binary), "initial_commit": INITIAL,
        "tools": {"git": git("--version"), "python": sys.version, "python_executable": sys.executable,
                  "node": run(["node", "--version"]).stdout.strip(),
                  "pyright": run([pyright, "--version"]).stdout.strip(), "sqlite": sqlite3.sqlite_version,
                  "sqlite_source_id": sqlite_source, "sqlite_extension_sha256": digest(Path(_sqlite3.__file__))},
        "phases": {},
    }
    snapshots = {rule: snapshot(out, rule) for rule in ("initial", "confirmed")}
    def infrastructure(files):
        return {f: sha for f, sha in files.items() if Path(f).suffix in {".py", ".mjs", ".sql"}
                and f not in {"python_policy.py", "test_python_policy.py"}}

    common = infrastructure(snapshots["initial"])
    require(common == infrastructure(snapshots["confirmed"]),
            "Shared host, build, adapter or SQL changed between rules")
    report["shared_host_sha256"] = common
    archive = json.loads((HERE / "recorded/verification.json").read_text())
    require(archive["initial_commit"] == INITIAL and archive["compiler"]["baseline"] == BASE,
            "Archive uses a different service or compiler baseline")
    for rule, hashes in snapshots.items():
        print(f"Checking {rule} service", flush=True)
        actual = phase(out, rule, binary, pyright, hashes)
        require(portable_identity(actual) == portable_identity(archive["phases"][rule]),
                f"{rule}: source, AINPL revision or Wasm differs from the recorded identity")
        report["phases"][rule] = actual
    report["portable_identities_match_archive"] = True
    report["staged_control"] = staged(out)
    report["backend_rollback"] = backend_rollback(out)
    save(out / "verification.json", report)
    print(f"PASS: {out / 'verification.json'}")


if __name__ == "__main__":
    main()
