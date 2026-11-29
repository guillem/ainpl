"""Verify the pinned artifacts, run both state and timing experiments, and check raw evidence."""
import argparse
import hashlib
from importlib.metadata import distribution
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = ROOT / "examples/reservations"
BASE = "72408573438b5ceada2cf59f9daf1f07e6ca514d"
FIXED = ["src", "tests", "Cargo.toml", "Cargo.lock", "examples/reservations/policy.json",
         "examples/reservations/python_policy.py", "examples/reservations/schema.sql",
         "examples/reservations/build.py", "examples/reservations/invoke.mjs",
         "benchmarks/reservations/oracle.py", "benchmarks/reservations/workload.json"]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def output(*command):
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--pyright", required=True)
    parser.add_argument("--rounds", type=int, default=6, choices=range(1, 7))
    parser.add_argument("--pairs", type=int, default=12)
    parser.add_argument("--cold-blocks", type=int, default=6, choices=range(1, 7))
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("choose an empty output directory")
    pyright = shutil.which(args.pyright)
    if not pyright:
        parser.error("supply an installed Pyright executable")
    binary = args.binary.resolve(strict=True)
    py = [sys.executable, "-B"]
    dep = distribution("wasmtime")
    lock = APP / "requirements-embedded.txt"
    if f"wasmtime=={dep.version} " not in lock.read_text():
        raise ValueError("install the hash-locked Wasmtime wheel listed in the application")
    libs = [dep.locate_file(f) for f in dep.files or () if f.name.endswith((".dylib", ".so", ".dll"))]
    if len(libs) != 1:
        raise ValueError(f"expected one Wasmtime native runtime in the installed wheel: {libs}")
    subprocess.run(["git", "diff", "--exit-code", BASE, "--", *FIXED], cwd=ROOT, check=True)
    if output("git", "ls-files", "--others", "--exclude-standard", "--", *FIXED):
        raise ValueError("the fixed compiler/policy/workload scope contains untracked files")
    wasm = out / "policy.wasm"
    build = json.loads(output(*py, APP / "build.py", "--binary", binary, "--out", wasm))
    original = json.loads(output("git", "show",
                                 BASE + ":benchmarks/reservations/recorded/verification.json"))
    if build != original["phases"]["confirmed"]["build"] or sha(wasm) != build["wasm_sha256"]:
        raise ValueError("the compiled policy differs from the previous experiment")
    static = json.loads(output(pyright, "--pythonpath", sys.executable, "--outputjson",
                               *sorted(APP.glob("*.py"))))
    if static["generalDiagnostics"] or not static["summary"]["filesAnalyzed"]:
        raise ValueError(f"unexpected Pyright findings: {static}")
    versions = {"source": output("git", "rev-parse", "HEAD"), "baseline": BASE,
                "compiler_tree": output("git", "rev-parse", BASE + ":src"),
                "fixed_paths": FIXED, "build": build, "compiler_sha256": sha(binary),
                "dependency_lock_sha256": sha(lock), "wasmtime": dep.version,
                "wasmtime_library": libs[0].name, "wasmtime_library_sha256": sha(libs[0]),
                "pyright": static}
    (out / "versions.json").write_text(json.dumps(versions, indent=2) + "\n")

    def run(script, *extra):
        subprocess.run([*py, HERE / script, *extra], cwd=ROOT, check=True)

    run("correctness.py", "--binary", binary, "--wasm", wasm, "--out", out / "correctness")
    run("timing.py", "--wasm", wasm, "--out", out / "timing", "--rounds", str(args.rounds),
        "--pairs", str(args.pairs), "--cold-blocks", str(args.cold_blocks))
    run("audit.py", out / "timing")
    if sha(wasm) != build["wasm_sha256"]:
        raise ValueError("the previously verified artifact changed during replay")


if __name__ == "__main__":
    main()
