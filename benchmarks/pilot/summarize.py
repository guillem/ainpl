#!/usr/bin/env python3
"""Verify recorded trial coverage, trace hashes and model usage; print measured totals."""

import argparse
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import statistics
import sys
import tempfile


def digest(events):
    data = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in events)
    return hashlib.sha256(data.encode()).hexdigest()


def regrade(row, wire, binary):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from discovery_project import Fixture, Project, grade
    finally:
        sys.path.pop(0)
    fixture = Fixture(row["seed"], row["unrelated_functions"], row["wholesale_callers"],
                      row["arm"].startswith("python-"))
    with tempfile.TemporaryDirectory(prefix="ainpl-regrade-") as temporary:
        project = Project(row["arm"], Path(temporary), str(binary.resolve()), fixture)
        for item in wire:
            message = item["message"]
            if item["direction"] == "action":
                if message["op"] == "finish":
                    result = grade(project, message.get("affected"))
                    if any(row.get(key) != value for key, value in result.items()):
                        raise ValueError(f"Replayed grade differs for {row['arm']} at seed {row['seed']}")
                    return
                try:
                    reply = {"ok": True, "result": project.apply(message)}
                except (KeyError, ValueError, TypeError, SyntaxError, OSError) as exc:
                    reply = {"ok": False, "error": str(exc)}
            elif item["direction"] == "response" and reply != message:
                raise ValueError(f"Replayed tool response differs for {row['arm']} at seed {row['seed']}")
    raise ValueError("Missing finish action in recorded trace")


def summarize(folder, binary=None):
    metadata = json.loads((folder / "metadata.json").read_text())
    results = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
    with gzip.open(folder / "transcripts.jsonl.gz", "rt", encoding="utf-8") as archive:
        transcripts = {r["trace"]: r["events"] for r in map(json.loads, archive)}
    arms = metadata["arms"]
    schedule = [(fmt, block + 1, position + 1, seed, arm)
                for fmt in metadata["output_formats"]
                for block, seed in enumerate(metadata["seeds"])
                for position, arm in enumerate(arms[block:] + arms[:block])]
    if len(results) != len(schedule) or len(transcripts) != 2 * len(schedule):
        raise ValueError("Incomplete set of trials or traces")
    groups = defaultdict(list)
    for row, planned in zip(results, schedule):
        actual = tuple(row[k] for k in ("output_format", "block", "position", "seed", "arm"))
        if actual != planned or row["model_seed"] != row["seed"]:
            raise ValueError(f"Trial order or pairing differs: expected {planned}, got {actual}")
        fmt, block, position, seed, arm = planned
        prefix = f"{fmt}-{block}-{position}-{arm}"
        model = transcripts[prefix + ".model.jsonl"]
        wire = transcripts[prefix + ".wire.jsonl"]
        if digest(model) != row["model_trace_sha256"] or digest(wire) != row["wire_trace_sha256"]:
            raise ValueError(f"Trace integrity mismatch for {prefix}")
        start = model[0]
        if (start["event"] != "start" or start["seed"] != seed or start["envelope"]["arm"] != arm
                or model[-1]["event"] != "end" or wire[0]["direction"] != "prompt"
                or wire[0]["message"] != start["envelope"]
                or any(e["seed"] != seed or e["arm"] != arm for e in wire)):
            raise ValueError(f"Archived prompt or seed differs from its schedule for {prefix}")
        turns = [e for e in model if e["event"] == "turn"]
        for index, turn in enumerate(turns, start=1):
            reported = turn["usage"]
            if (turn["turn"] != index or turn["preflight_tokens"] != reported["prompt_tokens"]
                    or reported["total_tokens"] != reported["prompt_tokens"] + reported["completion_tokens"]):
                raise ValueError(f"Turn {index} usage or order differs for {prefix}")
        usage = {"input_tokens": sum(t["usage"]["prompt_tokens"] for t in turns),
                 "output_tokens": sum(t["usage"]["completion_tokens"] for t in turns)}
        if (usage != row["driver_reported_usage"] or model[-1]["usage"] != usage
                or len(turns) != row["model_turns"]):
            raise ValueError(f"Model accounting mismatch for {prefix}")
        tool_events = [e for e in model if e["event"] == "tool"]
        expected_wire = [("prompt", start["envelope"])]
        for event in tool_events:
            expected_wire.extend([("action", event["action"]), ("response", event["reply"])])
        expected_wire.append(("action", {"op":"finish", "affected":model[-1]["affected"], "usage":usage}))
        if [(e["direction"], e["message"]) for e in wire] != expected_wire:
            raise ValueError(f"Scored actions differ from model/tool trace for {prefix}")
        if (len(tool_events) != row["tool_calls"]
                or sum(not e["reply"]["ok"] for e in tool_events) != row["tool_errors"]):
            raise ValueError(f"Tool accounting mismatch for {prefix}")
        if binary is not None:
            regrade(row, wire, binary)
        groups[fmt, arm].append(row)
    print("format,arm,successes,trials,tool_calls,tool_errors,reported_input_tokens,"
          "reported_output_tokens,partial_usage_trials,median_wall_seconds")
    for (fmt, arm), rows in groups.items():
        print(",".join(map(str, (fmt, arm, sum(r["success"] for r in rows), len(rows),
                                 sum(r["tool_calls"] for r in rows), sum(r["tool_errors"] for r in rows),
                                 sum(r["driver_reported_usage"]["input_tokens"] for r in rows),
                                 sum(r["driver_reported_usage"]["output_tokens"] for r in rows),
                                 sum(not r.get("usage_complete", True) for r in rows),
                                 round(statistics.median(r["wall_ms"] for r in rows) / 1000, 2)))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path(__file__).parent / "recorded")
    parser.add_argument("--regrade", metavar="AINPL_BINARY", type=Path,
                        help="replay each scored action and compare all tool replies and correctness checks")
    args = parser.parse_args()
    summarize(args.directory, args.regrade)
