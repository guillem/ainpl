"""Compare three persistent reservation services against a shared SQLite workload."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
import hashlib
from itertools import permutations
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import subprocess
import sys
from threading import Barrier
import time

if __package__:
    from .client import Client
else:
    from client import Client

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
APP = ROOT / "examples/reservations"
sys.path.insert(0, str(HERE.parent / "reservations"))
from oracle import rows as oracle_rows, transition

ARMS = ("ainpl-spawn", "ainpl", "python")
METRICS = ("policy_ns", "compute_ns", "write_ns", "wait_ns")
CLOCK = time.monotonic_ns


def save(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def output(*command):
    return subprocess.check_output(command, cwd=ROOT, text=True, timeout=20).strip()


def environment(wasm):
    cpu = platform.processor()
    if sys.platform == "darwin":
        model = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True,
                               timeout=10, text=True)
        cpu = model.stdout.strip() if model.returncode == 0 else "unavailable"
    elif Path("/proc/cpuinfo").is_file():
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith(("model name", "Hardware")):
                cpu = line.partition(":")[2].strip()
                break
    with closing(sqlite3.connect(":memory:")) as db:
        sqlite_id = db.execute("SELECT sqlite_source_id()").fetchone()[0]
    return {
        "platform": platform.platform(), "machine": platform.machine(), "cpu": cpu,
        "logical_cpus": os.cpu_count(), "python": sys.version, "python_executable": sys.executable,
        "node": output("node", "--version"), "sqlite_version": sqlite3.sqlite_version,
        "sqlite_source_id": sqlite_id, "checkout": output("git", "rev-parse", "HEAD"),
        "wasm_sha256": digest(wasm), "schema_sha256": digest(APP / "schema.sql"),
        "clock": time.get_clock_info("monotonic").implementation, "timing_sha256": digest(Path(__file__)),
    }


def read_reply(client):
    response = client.recv()
    return CLOCK(), response


def dispatch(pool, clients, commands, order):
    """Arm readers before dispatch so a slow first reply cannot mask a fast second one."""
    pending = {peer: pool.submit(read_reply, clients[peer]) for peer in order}
    sent = {}
    for peer in order:
        sent[peer] = CLOCK()
        clients[peer].send(commands[peer])
    results = []
    for peer in order:
        end, response = pending[peer].result(timeout=30)
        results.append({
            "peer": peer, "sent_ns": sent[peer], "received_ns": end, "e2e_ns": end - sent[peer],
            "command": commands[peer], "exit": response["exit"], "reply": response["reply"],
            "metrics": response["metrics"],
        })
    return results


def grade_pair(state, events):
    """Accept any serial order allowed by the independent request state machine."""
    for order in permutations(events):
        after = state
        for event in order:
            after, expected = transition(after, event["command"], "confirmed")
            if event["exit"] != 0 or event["reply"] != expected:
                break
        else:
            return after
    raise ValueError(f"no legal order for {[(e['command'], e['exit'], e['reply']) for e in events]}")


def grade(events, db_path):
    state = {}
    for step in events:
        state = grade_pair(state, step["events"])
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
        journal = db.execute("PRAGMA journal_mode").fetchone()[0]
        schema = db.execute("SELECT sql FROM sqlite_schema WHERE name='reservations'").fetchone()[0]
        actual = [list(row) for row in db.execute(
            "SELECT performance,seat,owner FROM reservations ORDER BY performance,seat")]
    if journal != "wal" or schema != (APP / "schema.sql").read_text().strip().removesuffix(";"):
        raise ValueError(f"unexpected reopened journal mode or schema: {journal!r}, {schema!r}")
    if actual != oracle_rows(state):
        raise ValueError(f"reopened rows differ from legal request history: {actual!r}, {oracle_rows(state)!r}")
    return {"journal_mode": journal, "schema_matches": True, "rows": len(actual),
            "rows_sha256": hashlib.sha256(json.dumps(actual, separators=(",", ":")).encode()).hexdigest()}


def distribution(values):
    ordered = sorted(values)
    return {"n": len(ordered), "median": statistics.median(ordered),
            "p95": ordered[math.ceil(.95 * len(ordered)) - 1]} if ordered else {"n": 0}


def overlap(a_start, a_end, b_start, b_end):
    return max(a_start, b_start) < min(a_end, b_end)


def paired_overlap(steps):
    counts = {"pairs": len(steps), "outstanding_requests": 0, "begin_through_commit": 0,
              "wait_during_peer_write": 0, "pairs_with_transaction_metrics": 0}
    for step in steps:
        a, b = step["events"]
        counts["outstanding_requests"] += overlap(
            a["sent_ns"], a["received_ns"], b["sent_ns"], b["received_ns"])
        m, n = a["metrics"], b["metrics"]
        if not all(all(type(t.get(k)) is int for k in ("begin_ns", "acquired_ns", "done_ns"))
                   and 0 < t["begin_ns"] <= t["acquired_ns"] <= t["done_ns"] for t in (m, n)):
            continue
        counts["pairs_with_transaction_metrics"] += 1
        counts["begin_through_commit"] += overlap(m["begin_ns"], m["done_ns"], n["begin_ns"], n["done_ns"])
        counts["wait_during_peer_write"] += (
            overlap(m["begin_ns"], m["acquired_ns"], n["acquired_ns"], n["done_ns"]) or
            overlap(n["begin_ns"], n["acquired_ns"], m["acquired_ns"], m["done_ns"]))
    return counts


def summarize(events, elapsed_ns):
    statuses = Counter(e["reply"]["status"] for e in events)
    booked = sum(e["reply"]["status"] == "booked" and e["exit"] == 0 for e in events)
    return {
        "requests": len(events), "elapsed_ns": elapsed_ns, "responses_per_s": len(events) * 1e9 / elapsed_ns,
        "booked_per_s": booked * 1e9 / elapsed_ns, "outcomes": dict(statuses),
        "busy": statuses["busy"], "errors_except_busy": sum(e["exit"] not in (0, 75) for e in events),
        "e2e_ns": distribution(e["e2e_ns"] for e in events),
        "e2e_ns_by_status": {s: distribution(e["e2e_ns"] for e in events if e["reply"]["status"] == s)
                             for s in statuses},
        **{k: distribution(e["metrics"][k] for e in events if type(e["metrics"].get(k)) is int)
           for k in METRICS},
    }


def check_stats(arm, stats, pairs, hosts):
    for i, snapshots in enumerate(stats):
        for key, decisions in (("warm", 5), ("final", 5 + pairs)):
            reading = snapshots[key]
            count = {"ainpl-spawn": decisions, "ainpl": 1, "ainpl-embedded": 1, "python": 0}[arm]
            starts = 0 if arm == "ainpl-embedded" else count
            for metric, expected in (("starts", starts), ("instances", count), ("modules", count),
                                     ("decisions", decisions)):
                if reading.get(metric) != expected:
                    raise ValueError(f"peer {i} {key}: expected {metric}={expected}, observed {reading}")
            if arm == "ainpl" and (not reading["worker_pid"] or reading["instance_decisions"] != decisions):
                raise ValueError(f"peer {i} {key}: inconsistent reused instance: {reading}")
            if arm == "ainpl-embedded" and (reading["worker_pid"] is not None
                    or reading["engine_pid"] != hosts[i]["pid"] or reading["instance_decisions"] != decisions):
                raise ValueError(f"peer {i} {key}: inconsistent embedded instance: {reading}")
        if arm == "ainpl" and snapshots["warm"]["worker_pid"] != snapshots["final"]["worker_pid"]:
            raise ValueError(f"peer {i} changed worker during steady-state measurement")
    if arm == "ainpl" and stats[0]["final"]["worker_pid"] == stats[1]["final"]["worker_pid"]:
        raise ValueError("independent hosts share a worker PID")


def initialize(arm, db_path, wasm):
    initialized = output(sys.executable, "-B", APP / "service.py", "--arm", arm,
                         "--db", db_path, "--wasm", wasm, "init")
    if json.loads(initialized) != {"owner": None, "status": "ready"}:
        raise ValueError(f"could not initialize {db_path}: {initialized}")


def run_cell(arm, workload, round_number, pairs, wasm, out):
    label = {"arm": arm, "workload": workload, "round": round_number}
    db_path = out / "databases" / f"{round_number}-{workload}-{arm}.db"
    initialize(arm, db_path, wasm)
    history = []
    with ExitStack() as stack:
        clients = []
        for _ in range(2):
            client = Client(arm, db_path, wasm, metrics=True)
            stack.callback(client.close)
            clients.append(client)
        hosts = [{"pid": c.pid, "ready": c.ready, "startup_ns": c.startup_ns} for c in clients]
        if clients[0].pid == clients[1].pid or any(c.ready["sqlite_version"] != sqlite3.sqlite_version for c in clients):
            raise ValueError(f"client identity or SQLite version mismatch: {hosts}")
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=2))
        gate = Barrier(3)
        readers = [pool.submit(gate.wait, 10) for _ in clients]
        gate.wait(10)
        for f in readers:
            f.result()
        for peer in range(2):
            actor = 501 + peer
            for i, command in enumerate([
                ["book", 1, peer + 1, actor], ["book", 2, peer + 1, actor],
                ["cancel", 2, peer + 1, actor, "--confirm"], ["book", 2, peer + 1, actor],
                ["cancel", 2, peer + 1, actor, "--confirm"],
            ]):
                events = dispatch(pool, clients, {peer: command}, (peer,))
                history.append({"phase": "cold" if i == 0 else "warmup", "pair": i, "events": events})
        warm = [c.stats() for c in clients]
        steady = []
        started = CLOCK()
        for pair in range(pairs):
            order = (pair % 2, 1 - pair % 2)
            commands = {p: ["book", 3, 1 + 2 * pair + (p if workload == "low" else 0), 501 + p]
                        for p in order}
            if workload == "hot":
                events = dispatch(pool, clients, commands, order)
            else:
                events = []
                for peer in order:
                    events.extend(dispatch(pool, clients, commands, (peer,)))
            steady.append({"phase": "steady", "pair": pair, "events": events})
        stop = CLOCK()
        stats = [{"warm": before, "final": c.stats()} for before, c in zip(warm, clients)]
        history.extend(steady)
    raw = [{**label, "phase": step["phase"], "pair": step["pair"], **e}
           for step in history for e in step["events"]]
    measured = [e for e in raw if e["phase"] == "steady"]
    cell = {**label, "hosts": hosts, "runtime": stats, "started_ns": started, "stopped_ns": stop,
            "steady": summarize(measured, stop - started), "overlap": paired_overlap(steady),
            "db_file": db_path.relative_to(out).as_posix(), "findings": []}
    try:
        cell["persisted"] = grade(history, db_path)
        check_stats(arm, stats, pairs, hosts)
        expected = {"booked": pairs, "conflict": pairs} if workload == "hot" else {"booked": 2 * pairs}
        if cell["steady"]["outcomes"] != expected:
            raise ValueError(f"expected workload outcomes {expected}, saw {cell['steady']['outcomes']}")
        if cell["overlap"]["pairs_with_transaction_metrics"] != pairs:
            raise ValueError("some transaction timing samples missing")
        if any(cell["steady"][key]["n"] != len(measured) for key in METRICS):
            raise ValueError("some policy/transaction duration samples missing")
        if workload == "low" and cell["overlap"]["outstanding_requests"]:
            raise ValueError("sequentially dispatched requests overlapped")
    except ValueError as exc:
        cell["findings"].append(str(exc))
    return cell, raw


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--wasm", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True, help="new or empty output directory")
    cli.add_argument("--rounds", type=int, choices=range(1, 7), default=6)
    cli.add_argument("--pairs", type=int, default=12)
    args = cli.parse_args()
    if not 1 <= args.pairs <= 10000:
        cli.error("--pairs must be between 1 and 10000")
    wasm = args.wasm.resolve(strict=True)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        cli.error("--out must be empty")
    (out / "databases").mkdir()
    orders = list(permutations(ARMS))[:args.rounds]
    metadata = {"environment": environment(wasm), "pairs_per_cell": args.pairs, "arm_orders": orders,
                "workload_orders": [("low", "hot") if i % 2 == 0 else ("hot", "low") for i in range(len(orders))]}
    save(out / "metadata.json", metadata)
    run_warm(ARMS, wasm, out, metadata)


def run_warm(arms, wasm, out, metadata):
    cells, events = [], []
    with (out / "requests.jsonl").open("w") as requests, (out / "cells.jsonl").open("w") as reports:
        for i, order in enumerate(metadata["arm_orders"]):
            for workload in metadata["workload_orders"][i]:
                for arm in order:
                    cell, raw = run_cell(arm, workload, i + 1, metadata["pairs_per_cell"], wasm, out)
                    for entry in raw:
                        requests.write(json.dumps(entry, separators=(",", ":")) + "\n")
                    reports.write(json.dumps(cell, separators=(",", ":")) + "\n")
                    requests.flush()
                    reports.flush()
                    cells.append(cell)
                    events.extend(raw)
                    print(f"round {i+1} {workload} {arm}: {cell['steady']['responses_per_s']:.1f} responses/s"
                          + (f" {cell['findings']}" if cell["findings"] else ""), flush=True)
    summary = {}
    for arm in arms:
        arm_cells = [c for c in cells if c["arm"] == arm]
        summary[arm] = {
            "startup_ns": distribution(host["startup_ns"] for c in arm_cells for host in c["hosts"]),
            "cold_book_e2e_ns": distribution(e["e2e_ns"] for e in events if e["arm"] == arm and e["phase"] == "cold"),
        }
        for workload in ("low", "hot"):
            group = [c for c in arm_cells if c["workload"] == workload]
            samples = [e for e in events if e["arm"] == arm and e["workload"] == workload and e["phase"] == "steady"]
            measured = summarize(samples, sum(c["steady"]["elapsed_ns"] for c in group))
            measured["overlap"] = {k: sum(c["overlap"][k] for c in group) for k in group[0]["overlap"]}
            measured["round_responses_per_s"] = [c["steady"]["responses_per_s"] for c in group]
            summary[arm][workload] = measured
    findings = [{k: c[k] for k in ("round", "workload", "arm", "findings")} for c in cells if c["findings"]]
    save(out / "summary.json", {"arms": summary, "findings": findings})
    if findings:
        sys.exit(f"See correctness findings in {out / 'summary.json'}")
    print(f"PASS {out / 'summary.json'}")


if __name__ == "__main__":
    main()
