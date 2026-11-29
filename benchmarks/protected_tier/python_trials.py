"""Exercise Python's protected publication CLI on exact matched candidate trees."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from candidates import candidate, policy
from tier_review.fixture import python_tree_hash, read_tree, write_tree

CLI = Path(__file__).resolve().with_name("python_gate.py")


def require(condition, description):
    if not condition:
        raise ValueError(description)


def call(op, store, **fields):
    command = [sys.executable, "-I", "-B", str(CLI), op, "--store", str(store)]
    for key, value in fields.items():
        command.extend(["--" + key.replace("_", "-"), str(value)])
    run = subprocess.run(command, capture_output=True, text=True, timeout=90)
    if not run.stdout:
        raise RuntimeError(f"Python publication CLI returned no report: {run.stderr.strip()}")
    result = json.loads(run.stdout)
    require(run.returncode == (0 if result["ok"] else 1), "publication response and exit status disagree")
    return result


def head(store):
    response = call("head", store)
    require(response["ok"], f"cannot inspect accepted Python revision: {response}")
    return response


def materialize(seed, kind, dest):
    _, _, files = candidate(seed, kind)
    write_tree(dest, files)
    require(python_tree_hash(read_tree(dest)) == python_tree_hash(files), "inexact source materialization")
    return dest


def prepare_python(python_solver: Path, seed: int, root: Path) -> None:
    """Enroll the base and pin a privately copied regular solver for the outage trial."""
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    pinned = root / "python-solver"
    shutil.copy2(Path(python_solver).resolve(strict=True), pinned)
    fixture, _, _ = candidate(seed, "base")
    rule = policy(fixture, False)
    policy_path = root / "python-policy.json"
    policy_path.write_text(json.dumps(rule, sort_keys=True), encoding="utf-8")
    sources = materialize(seed, "base", root / "python-enrollment-sources")
    result = call("init", root / "store", policy=policy_path, sources=sources, z3=pinned)
    require(result["ok"], f"Python enrollment failed: {result}")
    require(result["candidate"] == python_tree_hash(read_tree(sources)), "enrollment source tree mismatch")
    require(head(root / "store") == result, "published Python enrollment differs from its receipt")
    (root / "python-trials.lock").touch()


@contextmanager
def solver_lease(base_root, outage):
    # Ordinary trials share this private binary; an outage trial exclusively
    # removes it for one invocation, then restores precisely the enrolled bytes.
    with (base_root / "python-trials.lock").open("r+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX if outage else fcntl.LOCK_SH)
        yield base_root / "python-solver"


def attempt(store, sources, expected_base):
    before = head(store)
    identity = python_tree_hash(read_tree(sources))
    result = call("publish", store, sources=sources, base=expected_base)
    after = head(store)
    if result["ok"]:
        require(result == after, "Python acceptance and accepted revision disagree")
        require(identity == after["candidate"], "published a different source tree from the submitted candidate")
    else:
        require(before == after, "refused Python candidate changed accepted HEAD or its receipt")
        if "candidate" in result["error"]:
            require(result["error"]["candidate"] == identity, "denial names a different candidate")
    require(before["policy_sha256"] == after["policy_sha256"], "trusted Python policy changed during publication")
    return {"accepted": result["ok"], "before": before["revision"], "after": after["revision"],
            "candidate": identity, "policy_sha256": before["policy_sha256"], "result": result}


def python_trial(solver: Path, seed: int, kind: str, sources: Path, root: Path, base_root: Path) -> dict:
    """Reproduce a protected attempt from the same enrollment, preserving its immediate result."""
    sources, root, base_root = (Path(p).resolve() for p in (sources, root, base_root))
    root.mkdir(parents=True, exist_ok=True)
    store = root / "store"
    shutil.copytree(base_root / "store", store)
    require(Path(solver).is_file(), "missing test-provisioning solver")
    initial = head(store)
    working = sources
    if kind == "dynamic":
        # The rejected working tree stays editable. Keep the original fixture
        # intact so the separate Git and runtime comparisons grade the same fault.
        working = root / "editable"
        shutil.copytree(sources, working)
    prerequisite = None
    with solver_lease(base_root, kind == "unavailable") as private_solver:
        if kind in ("erased", "dependency"):
            prep = "mirror" if kind == "erased" else "helper"
            path = materialize(seed, prep, root / prep)
            prerequisite = attempt(store, path, initial["revision"])
            require(prerequisite["accepted"], f"prerequisite {prep} failed: {prerequisite}")
        base = head(store)["revision"]
        if kind == "unavailable":
            require(private_solver.is_file() and not private_solver.is_symlink(), "expected private solver copy")
            absent = private_solver.with_name("python-solver.unavailable")
            os.rename(private_solver, absent)
            try:
                row = attempt(store, working, base)
            finally:
                os.rename(absent, private_solver)
            require(not row["accepted"] and row["result"]["error"]["code"] == "EVIDENCE_UNAVAILABLE",
                    "required missing evidence did not fail closed")
            row["restored"] = attempt(store, working, base)
            require(row["restored"]["accepted"], "restoring the pinned solver did not allow valid publication")
        else:
            row = attempt(store, working, base)
        if kind == "dynamic":
            require(not row["accepted"], "type-correct wrong-tier source unexpectedly published")
            materialize(seed, "correct", working)
            row["repair"] = attempt(store, working, base)
            require(row["repair"]["accepted"] and row["repair"]["after"] != base, "Python retry did not advance")
            row["stale"] = attempt(store, working, base)
            require(not row["stale"]["accepted"] and row["stale"]["result"]["error"]["code"] == "STALE_BASE",
                    "stale Python request did not fail")
    if prerequisite:
        row["prerequisite"] = prerequisite
    require(row["candidate"] == python_tree_hash(read_tree(sources)), "original Python candidate changed")
    row["enrolled_revision"] = initial["revision"]
    return row
