"""Measure complete first bookings and the prior two-peer workload with an embedded Wasm arm."""
import argparse
from importlib.metadata import version
from itertools import permutations
import json
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from reservation_runtime import timing as warm
from reservation_runtime.client import Client

ARMS = ("ainpl-embedded", "ainpl", "python")
COLD_METRICS = ("launch_to_ready_ns", "first_book_ns", "launch_to_first_reply_ns")


def cold_sample(arm, block, triplet, wasm, out):
    db = out / "databases" / f"cold-{block}-{triplet}-{arm}.db"
    warm.initialize(arm, db, wasm)
    warm.grade([], db)  # Verify an empty initialized store before the launch timestamp.
    command = ["book", 1, 1, 501]
    with Client(arm, db, wasm, metrics=True) as client:
        sent = warm.CLOCK()
        client.send(command)
        response = client.recv()
        received = warm.CLOCK()
        stats = client.stats()
    event = {"command": command, **response}
    sample = {
        "arm": arm, "block": block, "triplet": triplet, "pid": client.pid, "ready": client.ready,
        "launched_ns": client.started_ns, "ready_ns": client.ready_ns, "sent_ns": sent, "received_ns": received,
        "launch_to_ready_ns": client.startup_ns, "first_book_ns": received - sent,
        "launch_to_first_reply_ns": received - client.started_ns,
        "event": event, "runtime": stats, "db_file": db.relative_to(out).as_posix(),
    }
    try:
        sample["persisted"] = warm.grade([{"events": [event]}], db)
    except ValueError as exc:
        sample["finding"] = str(exc)
    return sample


def run_cold(orders, wasm, out):
    samples = []
    with (out / "cold.jsonl").open("w") as raw:
        for block, triplets in enumerate(orders, start=1):
            for triplet, order in enumerate(triplets, start=1):
                for arm in order:
                    sample = cold_sample(arm, block, triplet, wasm, out)
                    raw.write(json.dumps(sample, separators=(",", ":")) + "\n")
                    raw.flush()
                    if "finding" in sample:
                        raise ValueError(f"cold {arm} {block}/{triplet}: {sample['finding']}")
                    samples.append(sample)
            print(f"cold block {block}/{len(orders)} complete", flush=True)
    summary = {}
    for arm in ARMS:
        group = [s for s in samples if s["arm"] == arm]
        summary[arm] = {k: warm.distribution(s[k] for s in group) for k in COLD_METRICS}
        summary[arm]["block_median_total_ns"] = [
            median(s["launch_to_first_reply_ns"] for s in group if s["block"] == i)
            for i in range(1, len(orders) + 1)
        ]
    warm.save(out / "cold-summary.json", summary)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--wasm", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True, help="a new or empty directory on a local disk")
    cli.add_argument("--rounds", type=int, choices=range(1, 7), default=6)
    cli.add_argument("--pairs", type=int, default=12)
    cli.add_argument("--cold-blocks", type=int, choices=range(1, 7), default=6)
    args = cli.parse_args()
    if not 1 <= args.pairs <= 10000:
        cli.error("--pairs must be between 1 and 10000")
    wasm = args.wasm.resolve(strict=True)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        cli.error("--out must be empty")
    (out / "databases").mkdir()
    orders = list(permutations(ARMS))
    cold_orders = [orders[i:] + orders[:i] for i in range(args.cold_blocks)]
    metadata = {
        "environment": {**warm.environment(wasm), "wasmtime": version("wasmtime"),
                        "embedded_timing_sha256": warm.digest(Path(__file__)),
                        "client_sha256": warm.digest(HERE.parent / "reservation_runtime/client.py")},
        "pairs_per_cell": args.pairs, "arm_orders": orders[:args.rounds], "cold_orders": cold_orders,
        "workload_orders": [("low", "hot") if i % 2 == 0 else ("hot", "low") for i in range(args.rounds)],
    }
    warm.save(out / "metadata.json", metadata)
    run_cold(cold_orders, wasm, out)
    warm.run_warm(ARMS, wasm, out, metadata)


if __name__ == "__main__":
    main()
