#!/usr/bin/env python3
"""Check exact revision, compact export and Wasm digests from fresh stores."""
import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = {
    "discount": {
        "revision": "4a8c737b131be21913d4828ec46592f97c9ffd07e305d12a8cf4d5f5d6248b01",
        "export_sha256": "15583904cadaa41cd5344cdaa1840af572d5a522fe16f5767ca7ffc270c7ba73",
        "wasm_sha256": "4565a1bf4712f09784581a49626fded42857f3ff2e1ff616492228e48d1e6193",
    },
    "sums": {
        "revision": "4ed6d12cc374c95e2ccee872b527d1a650100d2270cf63925cd9b48345e08349",
        "export_sha256": "505ea9dd158e0fd626134d1c51cc3e02d8a01d9828da1325d484c17a36a13b08",
        "wasm_sha256": "cc024b5d4e82607485b254ec0eea10f4fc0dbbbc1da246647e04634d51a58d6d",
    },
}


def capture(binary, directory, fixture):
    store = directory / "store"
    module = directory / "program.wasm"

    def call(*args):
        proc = subprocess.run([binary, "--store", store, "--compact", *args], capture_output=True)
        if proc.returncode:
            raise RuntimeError(f"{args[0]} failed: {(proc.stdout + proc.stderr).decode(errors='replace')}")
        reply = json.loads(proc.stdout)
        if reply["ok"] is not True:
            raise RuntimeError(f"{args[0]} failed: {reply}")
        return reply["result"], proc.stdout

    call("init")
    imported, _ = call("import", ROOT / "examples" / f"{fixture}.json")
    head, _ = call("head")
    _, exported = call("export_program")
    built, _ = call("build", module)
    if imported["revision"] != head["revision"] or built["revision"] != head["revision"]:
        raise RuntimeError(f"{fixture}: import, HEAD and build disagree about the revision")
    return {
        "revision": head["revision"],
        "export_sha256": hashlib.sha256(exported).hexdigest(),
        "wasm_sha256": hashlib.sha256(module.read_bytes()).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target" / "debug" / "ainpl")
    parser.add_argument("--primitive-reference", type=Path, help="also check discount with a pre-sum AINPL binary")
    args = parser.parse_args()
    runs = [(args.binary, fixture, trial) for fixture in GOLDEN for trial in ("first", "repeat")]
    if args.primitive_reference:
        runs.append((args.primitive_reference, "discount", "pre-sum"))
    ok = True
    for binary, fixture, trial in runs:
        with tempfile.TemporaryDirectory(prefix="ainpl-repro-") as temp:
            actual = capture(binary.resolve(), Path(temp), fixture)
        mismatch = {k: {"expected": expected, "actual": actual[k]}
                    for k, expected in GOLDEN[fixture].items() if actual[k] != expected}
        print(json.dumps({"fixture": fixture, "trial": trial, **actual, "mismatch": mismatch}, sort_keys=True))
        ok = ok and not mismatch
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
