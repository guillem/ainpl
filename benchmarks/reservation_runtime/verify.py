"""Rebuild the pinned policy, check types, grade transactions and measure the three service arms."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = ROOT / "examples/reservations"
BASE = "7f1fe739df69895b772baaa7cabd97f28e2720b5"
PY = [sys.executable, "-B"]
POLICY_FILES = ["src", "Cargo.toml", "Cargo.lock", "examples/reservations/policy.json",
                "examples/reservations/python_policy.py", "examples/reservations/schema.sql",
                "examples/reservations/build.py", "benchmarks/reservations/oracle.py"]


def output(cmd):
    return subprocess.check_output(cmd, cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--pyright", required=True)
    parser.add_argument("--out", type=Path, required=True, help="new or empty directory")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    checker = shutil.which(args.pyright)
    if not checker:
        parser.error("supply the location of an installed Pyright executable")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("the output directory must be empty")
    subprocess.run(["git", "diff", "--exit-code", BASE, "--", *POLICY_FILES], cwd=ROOT, check=True)
    if output(["git", "ls-files", "--others", "--exclude-standard", "--", *POLICY_FILES]):
        raise ValueError("untracked files in the fixed compiler or policy scope")
    wasm = out / "policy.wasm"
    build = json.loads(output([*PY, APP / "build.py", "--binary", binary, "--out", wasm]))
    original = json.loads(output(["git", "show",
                                  BASE + ":benchmarks/reservations/recorded/verification.json"]))
    if build != original["phases"]["confirmed"]["build"]:
        raise ValueError(f"policy artifact differs from the confirmed service: {build}")
    # Keep this three-arm historical check usable without later optional engines.
    service_files = output(["git", "ls-tree", "-r", "--name-only", BASE,
                            "--", "examples/reservations"]).splitlines()
    static = json.loads(output([checker, "--outputjson", *[f for f in service_files if f.endswith(".py")]]))
    if static["generalDiagnostics"] or not static["summary"]["filesAnalyzed"]:
        raise ValueError(f"unexpected Pyright report: {static}")
    evidence = {"source": output(["git", "rev-parse", "HEAD"]), "baseline": BASE,
                "compiler_tree": output(["git", "rev-parse", BASE + ":src"]),
                "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
                "fixed_paths": POLICY_FILES, "build": build, "pyright": static}
    (out / "versions.json").write_text(json.dumps(evidence, indent=2) + "\n")
    for action in ("correctness", "timing"):
        subprocess.run([*PY, HERE / (action + ".py"), "--wasm", wasm, "--out", out / action],
                       cwd=ROOT, check=True)
    for path in (HERE / "recorded", out / "timing"):
        subprocess.run([*PY, HERE / "audit.py", path], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()
