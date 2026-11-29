"""Recalculate the cold and warm reports and replay ownership from archived replies."""
import argparse
from collections import defaultdict
import hashlib
from itertools import groupby, permutations
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reservation_runtime.audit import audit as audit_warm, dist, expect
from reservations.oracle import rows, transition

ARMS = ("ainpl-embedded", "ainpl", "python")


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def check_rows(reading, state):
    actual = rows(state)
    digest = hashlib.sha256(json.dumps(actual, separators=(",", ":")).encode()).hexdigest()
    expect(reading, {"schema_matches": True, "journal_mode": "wal", "rows": len(actual),
                     "rows_sha256": digest}, "observed reopened rows against replayed owners")


def check_cold(path, meta):
    blocks = meta["cold_orders"]
    orders = [list(order) for order in permutations(ARMS)]
    expect(1 <= len(blocks) <= 6, True, "number of cold blocks")
    expect(blocks, [orders[i:] + orders[:i] for i in range(len(blocks))], "balanced cold permutations")
    labels = [(i, j, arm) for i, block in enumerate(blocks, 1) for j, order in enumerate(block, 1)
              for arm in order]
    samples = lines(path / "cold.jsonl")
    expect([(s["block"], s["triplet"], s["arm"]) for s in samples], labels, "cold sample order")
    values = defaultdict(lambda: defaultdict(list))
    totals = defaultdict(list)
    previous_reply = 0
    for s in samples:
        arm, block, triplet = s["arm"], s["block"], s["triplet"]
        launch, ready, sent, received = (s[k] for k in ("launched_ns", "ready_ns", "sent_ns", "received_ns"))
        expect(previous_reply < launch < ready <= sent < received, True, "cold process and request span")
        expect(s["ready"], {"pid": s["pid"], "sqlite_version": meta["environment"]["sqlite_version"],
                            "ready": True}, "cold ready handshake")
        previous_reply = received
        for name, duration in (("launch_to_ready_ns", ready - launch), ("first_book_ns", received - sent),
                               ("launch_to_first_reply_ns", received - launch)):
            expect(s[name], duration, name)
            values[arm][name].append(duration)
        totals[arm, block].append(received - launch)
        expect(s["db_file"], f"databases/cold-{block}-{triplet}-{arm}.db", "fresh cold database")
        event = s["event"]
        expect(event["command"], ["book", 1, 1, 501], "cold booking")
        state, reply = transition({}, event["command"], "confirmed")
        expect((event["exit"], event["reply"]), (0, reply), "successful first booking")
        check_rows(s["persisted"], state)
        m = event["metrics"]
        expect(sent <= m["begin_ns"] <= m["acquired_ns"] <= m["done_ns"] <= received, True,
               "cold transaction inside booking")
        expect(m["write_ns"], m["done_ns"] - m["acquired_ns"], "cold writer duration")
        stats = s["runtime"]
        expect(stats["decisions"], 1, "the first booking was the only decision")
        expect(stats["last_compute_ns"], m["compute_ns"], "cold decision compute time")
        for k in ("modules", "instances"):
            expect(stats[k], int(arm != "python"), k)
        expect(stats["starts"], int(arm == "ainpl"), "Node worker starts")
        expect(stats["instance_decisions"], None if arm == "python" else 1, "cold instance decisions")
        if arm == "ainpl":
            expect(type(stats["worker_pid"]) is int and 0 < stats["worker_pid"] != s["pid"], True,
                   "Node worker in its own process")
        else:
            expect(stats["worker_pid"], None, "no child worker")
        if arm == "ainpl-embedded":
            expect(stats["engine_pid"], s["pid"], "embedded engine in cold service PID")
    reports = json.loads((path / "cold-summary.json").read_text())
    expect(set(reports), set(ARMS), "cold summary arms")
    print("cold arm          n   ready  first book  total median / p95 (ms)")
    for arm in ARMS:
        report = {name: dist(durations) for name, durations in values[arm].items()}
        report["block_median_total_ns"] = [median(totals[arm, i]) for i in range(1, len(blocks) + 1)]
        expect(reports[arm], report, "cold distributions and block medians")
        total = report["launch_to_first_reply_ns"]
        print(f"{arm:14} {total['n']:4} {report['launch_to_ready_ns']['median']/1e6:7.2f}"
              f" {report['first_book_ns']['median']/1e6:9.2f} {total['median']/1e6:9.2f} / {total['p95']/1e6:.2f}")


def check_warm_ownership(path):
    by_cell = defaultdict(list)
    for e in lines(path / "requests.jsonl"):
        by_cell[e["round"], e["workload"], e["arm"]].append(e)
    rates, waits = defaultdict(list), defaultdict(int)
    for cell in lines(path / "cells.jsonl"):
        load, arm = cell["workload"], cell["arm"]
        events = by_cell[cell["round"], load, arm]
        state = {}
        for (phase, _), group in groupby(events, key=lambda e: (e["phase"], e["pair"])):
            # Concurrent attempts on a free hot seat linearize with the successful INSERT first.
            if load == "hot" and phase == "steady":
                group = sorted(group, key=lambda e: e["reply"]["status"] != "booked")
            for e in group:
                state, reply = transition(state, e["command"], "confirmed")
                expect((e["exit"], e["reply"]), (0, reply), "warm state transition")
        check_rows(cell["persisted"], state)
        rates[arm, load].append(cell["steady"]["booked_per_s"])
        if load == "hot":
            waits[arm] += cell["overlap"]["wait_during_peer_write"]
    for arm in ARMS:
        expect(waits[arm] > 0, True, f"{arm} hot workload had a measured wait overlapping a peer writer")
        for load in ("low", "hot"):
            by_round = rates[arm, load]
            print(f"{arm} {load} round bookings/s range {min(by_round):.1f} – {max(by_round):.1f}")


def audit(path):
    meta = json.loads((path / "metadata.json").read_text())
    check_cold(path, meta)
    audit_warm(path, expected_arms=ARMS)
    check_warm_ownership(path)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path)
    try:
        audit(cli.parse_args().directory)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        cli.exit(1, f"audit failed: {exc}\n")
