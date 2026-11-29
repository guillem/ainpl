#!/usr/bin/env python3
"""Verify recorded trial coverage, trace hashes and model usage; print measured totals."""

import argparse
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import statistics


def digest(events):
    data = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in events)
    return hashlib.sha256(data.encode()).hexdigest()


def summarize(folder):
    metadata = json.loads((folder / "metadata.json").read_text())
    results = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
    with gzip.open(folder / "transcripts.jsonl.gz", "rt", encoding="utf-8") as archive:
        transcripts = {r["trace"]: r["events"] for r in map(json.loads, archive)}
    expected = {(fmt, seed, arm) for fmt in metadata["output_formats"]
                for seed in metadata["seeds"] for arm in metadata["arms"]}
    seen = set()
    groups = defaultdict(list)
    for row in results:
        key = (row["output_format"], row["seed"], row["arm"])
        if key in seen or key not in expected:
            raise ValueError(f"Unexpected trial {key}")
        seen.add(key)
        prefix = f"{key[0]}-{row['block']}-{row['position']}-{row['arm']}"
        model = transcripts[prefix + ".model.jsonl"]
        wire = transcripts[prefix + ".wire.jsonl"]
        if digest(model) != row["model_trace_sha256"] or digest(wire) != row["wire_trace_sha256"]:
            raise ValueError(f"Trace integrity mismatch for {prefix}")
        turns = [e for e in model if e["event"] == "turn"]
        usage = {"input_tokens": sum(t["usage"]["prompt_tokens"] for t in turns),
                 "output_tokens": sum(t["usage"]["completion_tokens"] for t in turns)}
        if (usage != row["driver_reported_usage"] or model[-1]["usage"] != usage
                or len(turns) != row["model_turns"]):
            raise ValueError(f"Model accounting mismatch for {prefix}")
        groups[key[0], key[2]].append(row)
    if seen != expected or len(transcripts) != 2 * len(seen):
        raise ValueError("Incomplete set of trials or traces")
    print("format,arm,successes,trials,tool_calls,tool_errors,input_tokens,output_tokens,median_wall_seconds")
    for (fmt, arm), rows in groups.items():
        print(",".join(map(str, (fmt, arm, sum(r["success"] for r in rows), len(rows),
                                 sum(r["tool_calls"] for r in rows), sum(r["tool_errors"] for r in rows),
                                 sum(r["driver_reported_usage"]["input_tokens"] for r in rows),
                                 sum(r["driver_reported_usage"]["output_tokens"] for r in rows),
                                 round(statistics.median(r["wall_ms"] for r in rows) / 1000, 2)))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path(__file__).parent / "recorded")
    summarize(parser.parse_args().directory)
