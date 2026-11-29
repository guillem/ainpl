#!/usr/bin/env python3
"""Compare a warm JSONL validation with a fresh process on exactly the same draft."""
import argparse
import json
import statistics
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def connection(command):
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def request(op, **fields):
            proc.stdin.write(json.dumps({"op":op, **fields}) + "\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            if not reply["ok"]:
                raise RuntimeError(reply)
            return reply["result"]
        try:
            yield request
        finally:
            proc.stdin.close()


def measure(fn, tx):
    start = time.monotonic_ns()
    report = fn("validate", tx=tx, profile=True)
    return report, (time.monotonic_ns()-start) / 1e6


def sample(binary, size, repeats):
    base = {"module":"main","params":[],"returns":"int","tests":[]}
    functions = {}
    for name, body in [("policy","1"),("caller","@policy()")]+[(f"noise{i}","4") for i in range(size)]:
        functions[name] = {**base,"name":name,"id":name,"body":body,"contract":{"ensures":["result >= 0"]}}
    timings = {"fresh":[],"warm":[]}
    with tempfile.TemporaryDirectory() as directory:
        command = [binary,"--store",directory,"api"]
        with connection(command) as warm:
            warm("init")
            tx = warm("begin_transaction")["tx"]
            warm("import_program",tx=tx,program={"modules":{"main":{"name":"main","id":"main"}},"functions":functions})
            warm("validate",tx=tx)
            for i in range(repeats):
                warm("replace_implementation",tx=tx,id="policy",body=str(i%2+2))
                # Reverse measurement order on alternate edits. Starting the process is outside the interval.
                with connection(command) as fresh:
                    fresh("head")
                    checks = [("warm",warm),("fresh",fresh)]
                    if i%2:
                        checks.reverse()
                    reports = {}
                    for label, fn in checks:
                        reports[label], elapsed = measure(fn,tx)
                        timings[label].append(elapsed)
                work = {k: data.pop("work") for k,data in reports.items()}
                if reports["fresh"] != reports["warm"] or not reports["warm"]["valid"]:
                    raise RuntimeError("incremental evidence diverged from fresh validation")
                if work["warm"]["evidence_reused"] != size or work["warm"]["elaboration_reused"] != size+1:
                    raise RuntimeError(work)
    return {"unrelated":size,"repeats":repeats,"work":work,
            "median_ms":{k:round(statistics.median(v),3) for k,v in timings.items()}}


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary",type=Path,default=Path("target/debug/ainpl"))
    p.add_argument("--sizes",nargs="+",type=int,default=[0,32,128])
    p.add_argument("--repeats",type=int,default=7)
    args=p.parse_args()
    if min(args.sizes)<0 or args.repeats<1:
        p.error("sizes must be nonnegative and repeats positive")
    for size in args.sizes:
        print(json.dumps(sample(args.binary.resolve(),size,args.repeats)),flush=True)
