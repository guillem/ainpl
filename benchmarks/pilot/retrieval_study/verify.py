"""Check all four saved model transcripts and replay native edits and grades offline."""
import argparse
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
from replay import replay
from study import BASE, DESIGN, HERE, MODEL, SCHEDULE, evidence, harness, hashfile, unpack


def verify(folder, binary):
    meta = json.loads((folder / "metadata.json").read_text())
    if (meta["model_sha256"] != MODEL or meta["study_sha256"]["design.md"] != DESIGN
            or meta["inputs_sha256"] != BASE["inputs_sha256"] or meta["settings"] != BASE["settings"]
            or meta["flags"] != BASE["server_flags"] or meta["server_version"] != BASE["server_version"]):
        raise ValueError("Input configurations disagree with the design")
    originals = {}
    if "resumed_observer_sha256" in meta:
        originals = json.loads(gzip.decompress((folder/"initial-observer.json.gz").read_bytes()))
        if set(originals) != {"study.py", "collect.py"}:
            raise ValueError("Incomplete original observer archive")
        for name, digest in meta["resumed_observer_sha256"].items():
            if hashfile(HERE/name) != digest:
                raise ValueError(f"Resumed observer changed: {name}")
    for name, digest in meta["study_sha256"].items():
        actual = hashlib.sha256(originals[name].encode()).hexdigest() if name in originals else hashfile(HERE/name)
        if actual != digest:
            raise ValueError(f"Study input changed: {name}")
    traces = json.loads(gzip.decompress((folder/"transcripts.json.gz").read_bytes()))
    rows = [json.loads(line) for line in (folder/"results.jsonl").read_text().splitlines()]
    if ([(r["seed"], r["condition"]) for r in rows] != SCHEDULE
            or meta["schedule"] != [list(pair) for pair in SCHEDULE] or len(traces) != 2 * len(rows)):
        raise ValueError("Incomplete or reordered paired schedule")
    with tempfile.TemporaryDirectory(prefix="ainpl-retrieval-replay-") as temp:
        snapshot = Path(temp)/"snapshot"
        unpack(snapshot)
        spec = importlib.util.spec_from_file_location("frozen_driver",snapshot/"benchmarks/pilot/driver.py")
        driver = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)
        for row in rows:
            trial = f"{row['seed']}-{row['condition']}"
            records = {}
            for kind in ("model","wire"):
                source = traces[f"{trial}.{kind}.jsonl"]
                if hashlib.sha256(source.encode()).hexdigest() != row[f"{kind}_trace_sha256"]:
                    raise ValueError(f"Trace checksum mismatch: {trial}.{kind}")
                records[kind] = [json.loads(line) for line in source.splitlines()]
            model, wire = records["model"], records["wire"]
            tools = [e for e in model if e["event"] == "tool"]
            if (row["tool_errors"] != sum(not e["reply"]["ok"] for e in tools)
                    or wire[-1]["message"]["affected"] != model[-1]["affected"]
                    or ("checks" in row and row["success"] != all(row["checks"].values()))
                    or any(e["arm"] != "ainpl-semantic" or e["seed"] != row["seed"] for e in wire)):
                raise ValueError(f"Scoring or tool counters disagree: {trial}")
            summary = evidence(row, model, wire)
            if any(row[k] != value for k, value in summary.items()):
                raise ValueError(f"Recorded outcomes disagree with trace: {trial}")
            discovery = harness(snapshot, row["condition"])
            envelope = discovery.envelope("ainpl-semantic")
            start = model[0]
            if (row["arm"] != "ainpl-semantic" or row["unrelated_functions"] != 12 or row["wholesale_callers"] != 2
                    or start["system"] != driver.INSTRUCTIONS or start["envelope"] != envelope
                    or start["seed"] != row["seed"] or start["response_format"] != driver.response_format(envelope,"schema")):
                raise ValueError(f"Prompt or fixture mismatch: {trial}")
            if binary:
                recovered = replay(snapshot,binary,temp,row["seed"],row["condition"],wire)
                if any(row.get(k) != v for k,v in recovered.items() if k not in ("wall_ms","interaction_ms")):
                    raise ValueError(f"Replayed outcome or counters differ: {trial}")
            print(f"{trial} success={row['success']} entry={bool(row['entry_lookup'])} "
                  f"calls={row['tool_calls']} turns={row['model_turns']} {row['driver_reported_usage']} "
                  f"termination={row['termination']} usage_complete={row['usage_complete']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=HERE/"recorded")
    parser.add_argument("--regrade", type=Path, help="replay tool responses and grade using this AINPL binary")
    options = parser.parse_args()
    verify(options.directory, options.regrade)
