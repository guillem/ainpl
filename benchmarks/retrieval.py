#!/usr/bin/env python3
"""Compare ranked and literal symbol retrieval on the frozen cross-module discovery fixture."""

import argparse
import json
import tempfile
from collections import defaultdict
from pathlib import Path

from adapters import Native, wire
from discovery_project import Fixture
from run import ROOT


def questions(fixture):
    wholesale = fixture.channels["wholesale"][0]
    return [
        ("wholesale entry", "shared policy for wholesale quotes", {wholesale}),
        ("checkout entry", "find quotes for retail checkout", {fixture.channels["checkout"][0]}),
        ("refund entry", "calculate quotes for refunds", {fixture.channels["refund"][0]}),
        ("partner entry", "partner allowances", set(fixture.channels["wholesale"][1:])),
        ("policy family", "discount limits", set(fixture.policies.values())),
        ("hidden wholesale implementation", "shared policy for wholesale quotes", {fixture.policies["wholesale"]}),
        ("underspecified entry", "quote", {wholesale}),
        ("exact name control", "wholesale_quote", {wholesale}),
        ("exact ID control", wholesale, {wholesale}),
        ("no overlap control", "ultraviolet parakeets", set()),
    ]


def assess(args, seed, size):
    fixture = Fixture(seed, size, 4, False)
    with tempfile.TemporaryDirectory(prefix="ainpl-retrieval-", dir=args.temp_dir) as temp:
        api = Native(args.binary, Path(temp))
        api.call("init")
        tx = api.call("begin_transaction")["tx"]
        api.call("import_program", tx=tx, program={"modules": fixture.modules, "functions": fixture.functions})
        api.call("commit_transaction", tx=tx)
        seeds = questions(fixture)
        requests = [{"op": op, "query": query, **({"limit": args.k} if op == "find_symbols" else {})}
                    for _, query, _ in seeds for op in ("search_symbols", "find_symbols")]
        hits = iter(api.batch(requests))
        for task, query, targets in seeds:
            for op in ("search_symbols", "find_symbols"):
                result = next(hits)
                shown = result[:args.k]
                ranks = [i for i, entity in enumerate(shown, 1) if entity["id"] in targets]
                first = min(ranks, default=None)
                if task in ("exact name control", "exact ID control") and first != 1:
                    raise ValueError(f"{op} failed {task} on seed {seed}")
                if task == "no overlap control" and result:
                    raise ValueError(f"{op} failed to abstain on the no-overlap control")
                yield {"seed": seed, "unrelated_functions": size, "task": task, "query": query, "op": op,
                       "first_relevant_rank": first, "hit_at_1": first == 1,
                       "hit_at_k": bool(ranks), "empty": not result, "raw_count": len(result),
                       "displayed_count": len(shown), "displayed_bytes": len(wire(shown).encode("utf-8")),
                       "top_ids": [e["id"] for e in shown], "relevant_ids": sorted(targets)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    parser.add_argument("--seeds", nargs="+", type=int, default=[19, 41, 59, 73, 97])
    parser.add_argument("--sizes", nargs="+", type=int, default=[0, 32, 128])
    parser.add_argument("--k", type=int, default=3)
    parser.add_argument("--details", type=Path, help="optional per-query JSONL")
    parser.add_argument("--temp-dir", type=Path)
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if args.k < 1 or min(args.sizes) < 0:
        parser.error("k must be positive and unrelated counts must be nonnegative")
    stats = defaultdict(lambda: {"trials": 0, "hit_at_1": 0, "hit_at_k": 0, "empty": 0, "displayed_bytes": 0})
    details = args.details.open("w", encoding="utf-8") if args.details else None
    try:
        for seed in args.seeds:
            for size in args.sizes:
                for row in assess(args, seed, size):
                    if details:
                        print(wire(row), file=details)
                    group = stats[row["task"], row["op"]]
                    group["trials"] += 1
                    for field in ("hit_at_1", "hit_at_k", "empty", "displayed_bytes"):
                        group[field] += row[field]
    finally:
        if details:
            details.close()
    for (task, op), counts in stats.items():
        print(wire({"task": task, "operation": op, "k": args.k, **counts}))


if __name__ == "__main__":
    main()
