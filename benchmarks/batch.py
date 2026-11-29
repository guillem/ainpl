#!/usr/bin/env python3
"""Compare one-call and individual signature migrations in a real AINPL store."""
import argparse
import json
import subprocess
import tempfile
import time
from pathlib import Path


def wire(value):
    return (json.dumps(value, separators=(",", ":")) + "\n").encode()


def trial(binary, fanout, mode, repair):
    with tempfile.TemporaryDirectory() as directory, subprocess.Popen(
        [binary, "--store", directory, "api"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        calls = sent = received = 0

        def request(op, **fields):
            nonlocal calls, sent, received
            data = wire({"op": op, **fields})
            proc.stdin.write(data)
            proc.stdin.flush()
            line = proc.stdout.readline()
            calls += 1
            sent += len(data)
            received += len(line)
            reply = json.loads(line)
            if not reply["ok"]:
                raise RuntimeError(reply)
            return reply["result"]

        def function(name, body):
            return {"id": name, "name": name, "module": "main", "params": [],
                    "returns": "int", "body": body}

        try:
            request("init")
            tx = request("begin_transaction")["tx"]
            names = [f"caller_{i}" for i in range(fanout)]
            funcs = [function("policy", "7")] + [function(n, "@policy()") for n in names]
            request("apply_edits", tx=tx, edits=[{"op": "create_function", "function": f} for f in funcs])
            request("commit_transaction", tx=tx)
            calls = sent = received = 0
            start = time.monotonic()
            tx = request("begin_transaction")["tx"]
            callers = request("get_callers", tx=tx, id="policy")
            edits = [{"op":"update_signature", "id":"policy", "params":[{"name":"x","ty":"int"}], "returns":"int"},
                     {"op":"replace_implementation", "id":"policy", "body":"x + 1"}]
            edits.extend({"op":"replace_implementation", "id":n, "body":"@policy(6)"} for n in callers)

            def apply(items):
                if mode == "individual":
                    for item in items:
                        request(tx=tx, **item)
                else:
                    request("apply_edits", tx=tx, edits=items)

            apply(edits[:-1] if repair else edits)
            if repair:
                report = request("validate", tx=tx)
                failed = {d["entity"] for d in report["diagnostics"] if d["code"] == "E_ARITY"}
                if report["valid"] or failed != {callers[-1]}:
                    raise RuntimeError(report)
                apply([edits[-1]])
            revision = request("commit_transaction", tx=tx)["revision"]
            metrics = {"mode":mode,"fanout":fanout,"repair":repair,"calls":calls,
                       "request_bytes":sent,"response_bytes":received,
                       "elapsed_ms":round(1000 * (time.monotonic()-start),2),"revision":revision}
            for n in names:
                if request("run", id=n, args=[]) != 7:
                    raise RuntimeError(f"incorrect result for {n}")
            return metrics
        finally:
            proc.stdin.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", type=Path, default=Path("target/debug/ainpl"))
    p.add_argument("--fanouts", type=int, nargs="+", default=[1, 8, 32])
    args = p.parse_args()
    for fanout in args.fanouts:
        if fanout < 1:
            p.error("fanout must be positive")
        revisions = set()
        for repair in (False, True):
            for mode in ("individual", "batch"):
                row = trial(args.binary.resolve(), fanout, mode, repair)
                revisions.add(row["revision"])
                print(json.dumps(row), flush=True)
        if len(revisions) != 1:
            raise RuntimeError("migration conditions produced different revisions")


if __name__ == "__main__":
    main()
