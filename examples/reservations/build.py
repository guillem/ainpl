#!/usr/bin/env python3
"""Validate and compile a reservation policy in an empty AINPL store."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
TARGET = HERE.parents[1] / "target"


def build(binary: Path, policy: Path, out: Path) -> dict[str, str]:
    source = policy.read_bytes()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temporary:
        work = Path(temporary)
        snapshot = work / "policy.json"
        snapshot.write_bytes(source)
        artifact = work / "policy.wasm"
        command = [str(binary.resolve()), "--compact", "--store", str(work / "store")]

        def run(*args: str) -> str:
            process = subprocess.run([*command, *args], capture_output=True, text=True)
            if process.returncode:
                raise RuntimeError(process.stderr.strip() or process.stdout.strip())
            return json.loads(process.stdout)["result"]["revision"]

        run("init")
        revision = run("import", str(snapshot))
        if run("build", str(artifact)) != revision:
            raise RuntimeError("build did not compile the imported revision")
        wasm_digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        artifact.replace(out)
    return {
        "revision": revision,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "wasm_sha256": wasm_digest,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=TARGET / "debug" / "ainpl")
    parser.add_argument("--policy", type=Path, default=HERE / "policy.json")
    parser.add_argument("--out", type=Path, default=TARGET / "reservations" / "policy.wasm")
    args = parser.parse_args()
    print(json.dumps(build(args.binary, args.policy, args.out), separators=(",", ":")))
