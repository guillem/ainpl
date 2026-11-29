"""Recompute a timing.py report from its raw request spans and runtime snapshots."""
import argparse
from collections import Counter, defaultdict
from itertools import permutations
import json
from pathlib import Path
from statistics import median


ARMS = ("ainpl-spawn", "ainpl", "python")
METRICS = ("policy_ns", "compute_ns", "wait_ns", "write_ns")


def expect(actual, expected, label):
    if actual != expected:
        raise ValueError(f"{label}: got {actual!r}, expected {expected!r}")


def dist(values):
    values = sorted(values)
    n = len(values)
    return {"n": n, "median": median(values), "p95": values[(95 * n + 99) // 100 - 1]}


def aggregate(events, elapsed):
    latencies = defaultdict(list)
    exits = Counter()
    for r in events:
        status = r["reply"]["status"]
        latencies[status].append(r["received_ns"] - r["sent_ns"])
        exits[r["exit"]] += 1
        expect(r["exit"], {"booked": 0, "conflict": 0, "busy": 75}.get(status, 1), status)
    counts = {status: len(values) for status, values in latencies.items()}
    return {
        "requests": len(events), "elapsed_ns": elapsed, "outcomes": counts,
        "responses_per_s": len(events) * 1e9 / elapsed,
        "booked_per_s": counts.get("booked", 0) * 1e9 / elapsed,
        "busy": counts.get("busy", 0), "errors_except_busy": len(events) - exits[0] - exits[75],
        "e2e_ns": dist(v for values in latencies.values() for v in values),
        "e2e_ns_by_status": {s: dist(v) for s, v in latencies.items()},
        **{key: dist(r["metrics"][key] for r in events) for key in METRICS},
    }


def intersects(left, right):
    return min(left[1], right[1]) > max(left[0], right[0])


def check_pairs(steady, pairs, workload):
    grouped = defaultdict(list)
    for r in steady:
        grouped[r["pair"]].append(r)
    expect(sorted(grouped), list(range(pairs)), "pair numbers")
    overlap = Counter(pairs=pairs, pairs_with_transaction_metrics=pairs, outstanding_requests=0,
                      begin_through_commit=0, wait_during_peer_write=0)
    for pair, events in grouped.items():
        expect(sorted(e["peer"] for e in events), [0, 1], f"pair {pair} peers")
        for e in events:
            peer = e["peer"]
            seat = 1 + 2 * pair + (peer if workload == "low" else 0)
            expect(e["command"], ["book", 3, seat, 501 + peer], "steady command")
        winners = [e for e in events if e["reply"]["status"] == "booked"]
        expect(len(winners), 2 if workload == "low" else 1, f"pair {pair} bookings")
        for e in events:
            won = e in winners
            expect(e["reply"], {"status": "booked" if won else "conflict",
                                "owner": (e if won else winners[0])["command"][3]}, "winner")
        a, b = [e["metrics"] for e in events]
        overlap["outstanding_requests"] += intersects(*[(e["sent_ns"], e["received_ns"]) for e in events])
        overlap["begin_through_commit"] += intersects((a["begin_ns"], a["done_ns"]), (b["begin_ns"], b["done_ns"]))
        overlap["wait_during_peer_write"] += any(
            intersects((x["begin_ns"], x["acquired_ns"]), (y["acquired_ns"], y["done_ns"]))
            for x, y in ((a, b), (b, a)))
    return overlap


def check_cell(c, events, pairs, sqlite_version):
    start, stop = c["started_ns"], c["stopped_ns"]
    expect(len(events), 2 * (5 + pairs), "requests across all phases")
    steady = [e for e in events if e["phase"] == "steady"]
    for e in events:
        m = e["metrics"]
        sent, received = e["sent_ns"], e["received_ns"]
        expect(e["e2e_ns"], received - sent, "request duration")
        expect(sent <= m["begin_ns"] <= m["acquired_ns"] <= m["done_ns"] <= received, True, "span order")
        expect(m["wait_ns"], m["acquired_ns"] - m["begin_ns"], "wait duration")
        expect(m["write_ns"], m["done_ns"] - m["acquired_ns"], "write duration")
        if e["phase"] == "steady":
            expect(start <= sent < received <= stop, True, "within steady span")
        else:
            expect(received <= start, True, "before steady span")
    expect(len(c["runtime"]), 2, "runtime snapshots")
    expect(len({h["pid"] for h in c["hosts"]}), 2, "distinct service PIDs")
    for peer, snapshots in enumerate(c["runtime"]):
        host = c["hosts"][peer]
        expect(host["ready"], {"ready": True, "pid": host["pid"], "sqlite_version": sqlite_version}, "handshake")
        history = [e for e in events if e["peer"] == peer]
        warm = [e for e in history if e["phase"] != "steady"]
        expect([e["phase"] for e in warm], ["cold"] + ["warmup"] * 4, "warmup decisions")
        for phase, sample in (("warm", warm), ("final", history)):
            stats = snapshots[phase]
            expect(stats["decisions"], len(sample), f"{phase} decisions")
            instances = {"ainpl": 1, "ainpl-embedded": 1, "ainpl-spawn": len(sample), "python": 0}[c["arm"]]
            expect(stats["starts"], 0 if c["arm"] == "ainpl-embedded" else instances, f"{phase} starts")
            for key in ("modules", "instances"):
                expect(stats[key], instances, f"{phase} {key}")
            expect(stats["last_compute_ns"], sample[-1]["metrics"]["compute_ns"], "last decision")
            if c["arm"] == "ainpl":
                expect(stats["instance_decisions"], len(sample), "reused instance decisions")
                expect(stats["worker_pid"], snapshots["warm"]["worker_pid"], "stable worker")
            elif c["arm"] == "ainpl-embedded":
                expect(stats["worker_pid"], None, "no child worker")
                expect(stats["engine_pid"], host["pid"], "embedded engine executes in service host")
                expect(stats["instance_decisions"], len(sample), "reused embedded instance decisions")
            else:
                expect((stats["worker_pid"], stats["instance_decisions"]), (None, None), "no live worker")
    if c["arm"] == "ainpl":
        workers = {s["warm"]["worker_pid"] for s in c["runtime"]}
        expect(len(workers) == 2 and all(type(w) is int and w > 0 for w in workers), True, "independent workers")
    summary = aggregate(steady, stop - start)
    overlap = check_pairs(steady, pairs, c["workload"])
    expect(summary, c["steady"], "cell summary")
    expect(dict(overlap), c["overlap"], "cell overlap")
    expect(c["findings"], [], "timing harness findings")
    return steady, summary, overlap


def audit(path, expected_arms=ARMS):
    def json_lines(name):
        return [json.loads(line) for line in (path / name).read_text().splitlines() if line.strip()]

    meta = json.loads((path / "metadata.json").read_text())
    recorded = json.loads((path / "summary.json").read_text())
    cells = json_lines("cells.jsonl")
    groups = defaultdict(list)
    for event in json_lines("requests.jsonl"):
        groups[event["round"], event["workload"], event["arm"]].append(event)
    arms = meta["arm_orders"]
    expect(arms, [list(order) for order in permutations(expected_arms)][:len(arms)], "rotated arm order")
    workloads = [["low", "hot"] if i % 2 == 0 else ["hot", "low"] for i in range(len(arms))]
    expect(meta["workload_orders"], workloads, "alternating workload order")
    order = [(i + 1, w, a) for i, run in enumerate(arms) for w in workloads[i] for a in run]
    expect([(c["round"], c["workload"], c["arm"]) for c in cells], order, "cell order")
    expect(set(groups), set(order), "request/cell join")

    pooled, cold, startup = defaultdict(list), defaultdict(list), defaultdict(list)
    for key, cell in zip(order, cells):
        _, workload, arm = key
        events = groups[key]
        try:
            pooled[arm, workload].append(check_cell(cell, events, meta["pairs_per_cell"],
                                                    meta["environment"]["sqlite_version"]))
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from exc
        startup[arm].extend(h["startup_ns"] for h in cell["hosts"])
        cold[arm].extend(e["e2e_ns"] for e in events if e["phase"] == "cold")

    print("arm         load    n  book conflict busy err  replies/s bookings/s  p50 ms  p95 ms  waiting-during-write/pairs")
    expect(recorded["findings"], [], "summary findings")
    expect(set(recorded["arms"]), set(expected_arms), "summary arms")
    for arm in expected_arms:
        arm_report = recorded["arms"][arm]
        expect(dist(startup[arm]), arm_report["startup_ns"], f"{arm} startup")
        expect(dist(cold[arm]), arm_report["cold_book_e2e_ns"], f"{arm} cold booking")
        for workload in ("low", "hot"):
            trials = pooled[arm, workload]
            total = aggregate([r for batch, _, _ in trials for r in batch],
                              sum(s["elapsed_ns"] for _, s, _ in trials))
            total["round_responses_per_s"] = [s["responses_per_s"] for _, s, _ in trials]
            overlap = {k: sum(o[k] for _, _, o in trials) for k in trials[0][2]}
            total["overlap"] = overlap
            expect(total, arm_report[workload], f"{arm} {workload} summary")
            statuses, e2e = total["outcomes"], total["e2e_ns"]
            print(f"{arm:11} {workload:4} {e2e['n']:4} {statuses['booked']:5} {statuses.get('conflict', 0):8}"
                  f" {total['busy']:4} {total['errors_except_busy']:3} {total['responses_per_s']:10.1f}"
                  f" {total['booked_per_s']:10.1f} {e2e['median']/1e6:7.3f} {e2e['p95']/1e6:7.3f}"
                  f"  {overlap['wait_during_peer_write']}/{overlap['pairs']}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    try:
        audit(cli.parse_args().directory)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        cli.exit(1, f"audit failed: {exc}\n")
