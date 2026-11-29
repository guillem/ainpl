"""Exercise the persistent service against the independent reservation state machine."""

import argparse
from contextlib import closing, contextmanager, ExitStack
import itertools
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import time

from client import Client

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "reservations"
sys.path.insert(0, str(PREVIOUS))
from oracle import reply, rows, transition
from replay import Trial, WORKLOAD, digest, read_rows, require


ARMS = ("ainpl-spawn", "ainpl", "python")


def group(pid):
    try:
        return os.getpgid(pid)
    except ProcessLookupError:
        return None


def event_after(client, name, start):
    # Each traced host handles many requests. Prior trace messages are in the
    # same pipe, so correlate each event with this dispatch on the host clock.
    while True:
        entry = client.wait_event(name)
        require(entry["pid"] == client.pid, f"{name}: unexpected service process")
        if entry["at_ns"] >= start:
            return entry


class PersistentTrial(Trial):
    # Trial supplies the previously frozen state machine checks, cancellation
    # history, schema/constraint inspection, and real statement/commit faults.
    @contextmanager
    def clients(self):
        with ExitStack() as stack:
            def launch():
                peer = Client(self.arm, self.db, self.args.wasm, trace=True)
                stack.callback(peer.close)
                return peer

            self.first, self.second = launch(), launch()
            require(self.first.pid != self.second.pid, "expected two independent service processes")
            yield
            services = [self.first.pid, self.second.pid]
            workers = [c.stats()["worker_pid"] for c in (self.first, self.second)]
        require(all(group(pid) is None for pid in services), "service still alive after close")
        require(all(group(w) != p for w, p in zip(workers, services) if w),
                "owned worker still alive after service shutdown")
        self.steps.append({"step": "clean_shutdown", "service_pids": services, "worker_pids": workers})

    def call(self, command):
        response = self.first.call(command)
        return {"command": command, "pid": self.first.pid, "exit": response["exit"], "reply": response["reply"]}

    def contended(self, name, requests, expect_timeout=False):
        commands = [["book", *item] for item in requests]
        clients = (self.first, self.second)[:len(commands)]
        record = {"step": name, "blocker_pid": os.getpid(), "commands": commands}
        self.steps.append(record)
        with closing(sqlite3.connect(self.db, isolation_level=None)) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            record["locked_ns"] = start = time.monotonic_ns()
            for peer, command in zip(clients, commands):
                peer.send(command)
            record["traces"] = []
            for peer in clients:
                connection = event_after(peer, "connection", start)
                begin = event_after(peer, "begin_immediate", start)
                record["traces"].append([connection, begin])
                require(Path(connection["database"]).resolve() == self.db
                        and connection["sqlite_version"] == sqlite3.sqlite_version
                        and all(connection[k] == v for k, v in WORKLOAD["database"].items()),
                        f"{name}: different database or settings: {connection}")
                require(connection["at_ns"] <= begin["at_ns"] <= time.monotonic_ns(),
                        f"{name}: BEGIN was outside the observed lock interval")
            if expect_timeout:
                result = clients[0].recv()
                elapsed = (time.monotonic_ns() - begin["at_ns"]) / 1_000_000
                record.update(clients=[result], begin_to_reply_ms=elapsed)
                self.check("timeout_under_external_write_lock", result, reply("busy"), self.state, code=75)
                require(elapsed >= WORKLOAD["database"]["busy_timeout"] - 50, "premature busy reply")
            record["release_start_ns"] = time.monotonic_ns()
            blocker.execute("COMMIT")
            record["released_ns"] = time.monotonic_ns()
        if expect_timeout:
            return
        actual = [peer.recv() for peer in clients]
        persisted = read_rows(self.db)
        record.update(clients=actual, rows=persisted)
        for ordering in itertools.permutations(range(len(clients))):
            candidate = self.state
            for i in ordering:
                candidate, expected = transition(candidate, commands[i], "confirmed")
                if actual[i]["exit"] != 0 or actual[i]["reply"] != expected:
                    break
            else:
                if rows(candidate) == persisted:
                    self.state = candidate
                    record["matching_serial_order"] = list(ordering)
                    return
        raise AssertionError(f"{name}: no serial ordering explains all replies and rows")

    def runtime_counts(self):
        key = (721, 315, 408)
        before = self.first.stats()
        self.step("runtime_first_booking", ["book", *key])
        first = self.first.stats()
        self.step("runtime_repeat_booking", ["book", *key])
        self.step("runtime_cancellation", ["cancel", *key, "--confirm"])
        final = self.first.stats()
        self.steps.append({"step": "runtime_counters", "service_pid": self.first.pid,
                           "before": before, "after_first": first, "after_three": final})
        require(before["decisions"] == 0 and first["decisions"] == 1 and final["decisions"] == 3,
                f"{self.arm}: wrong decision counts")
        for snapshot, n in ((first, 1), (final, 3)):
            expected = {"ainpl": 1, "ainpl-spawn": n, "python": 0}[self.arm]
            require(all(snapshot[k] == expected for k in ("starts", "modules", "instances")),
                    f"{self.arm}: incorrect runtime counts {snapshot}")
        if self.arm == "ainpl":
            require(group(first["worker_pid"]) == self.first.pid
                    and first["worker_pid"] == final["worker_pid"]
                    and first["instance_decisions"] == 1 and final["instance_decisions"] == 3,
                    "book and cancel did not use the same live worker and instance")

    def interrupt_worker(self, key, *, kill):
        # Verify these PIDs belong to our own isolated process group before any
        # signal. Halt the live worker, dispatch on its existing host, and use
        # an independent writer to confirm the INSERT transaction is in flight.
        before = self.first.stats()
        pid = before["worker_pid"]
        host = self.first.pid
        require(pid and pid != host and group(pid) == group(host) == host, "unexpected worker ownership")
        command = ["book", *key, 1983]
        label = "worker_killed" if kill else "worker_unresponsive"
        record = {"step": label, "command": command, "host_pid": host, "before": before}
        self.steps.append(record)
        os.kill(pid, signal.SIGSTOP)
        try:
            sent = time.monotonic_ns()
            self.first.send(command)
            record["inflight"] = event_after(self.first, "policy_call", sent)
            with closing(sqlite3.connect(self.db, isolation_level=None, timeout=0)) as probe:
                try:
                    probe.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    require((exc.sqlite_errorcode & 255) == sqlite3.SQLITE_BUSY,
                            f"{label}: expected another writer holding the lock, got {exc}")
                    record["independent_lock_probe"] = exc.sqlite_errorname
                else:
                    raise AssertionError(f"{label}: service held no writer during policy call")
            require(read_rows(self.db) == rows(self.state), f"{label}: staged booking visible before commit")
            if kill:
                os.kill(pid, signal.SIGKILL)
            response = self.first.recv()
            record["dispatch_to_failure_ms"] = (time.monotonic_ns() - sent) / 1_000_000
            self.check(label + "_rollback", response, reply("policy_error"), self.state, code=1)
            record["diagnostic"] = event_after(self.first, "policy_failure", sent)
            if not kill:
                require("timed out" in record["diagnostic"]["detail"],
                        f"{label}: expected a response deadline diagnostic")
        finally:
            if group(pid) == host:
                os.kill(pid, signal.SIGCONT)
        require(group(pid) != host, f"{label}: dead/unusable worker was not reaped")
        # A different process immediately acquires the seat that the failed
        # insertion targeted, then the same surviving host serves valid work.
        rival = ["book", *key, 1984]
        after, expected = transition(self.state, rival, "confirmed")
        self.check(label + "_other_writer", {"pid": self.second.pid, "command": rival,
                                            **self.second.call(rival)}, expected, after)
        self.step(label + "_same_host_retry", command)
        self.step(label + "_same_host_confirmed_cancellation", ["cancel", *key, 1984, "--confirm"])
        recovered = self.first.stats()
        record["recovered"] = recovered
        require(group(recovered["worker_pid"]) == host and recovered["worker_pid"] != pid
                and recovered["instance_decisions"] == 2
                and recovered["decisions"] == before["decisions"] + 2
                and all(recovered[k] == before[k] + 1 for k in ("starts", "modules", "instances")),
                f"{label}: expected one new worker and instance for both subsequent decisions")

    def run(self):
        with self.clients():
            self.initialize()
            self.runtime_counts()
            races = WORKLOAD["races"]
            for name, requests in races.items():
                self.contended(name, requests)
                if name == "same_seat":
                    retained, previous_owner = self.same_seat_history(requests)
            self.contended("until_timeout", [WORKLOAD["locked_book"]], expect_timeout=True)
            self.step("retry_after_busy", ["book", *WORKLOAD["locked_book"]])
            self.storage_fault()
            self.commit_fault()
        self.constraint_after_restart(retained, previous_owner)
        with self.clients():
            self.step("restarted_host_reads_rebooked_seat", ["show", *retained])
            if self.arm == "ainpl":
                self.step("warm_restarted_host", ["book", *retained, self.state[retained]])
                self.interrupt_worker((1001, 1002), kill=True)
                self.interrupt_worker((1001, 1003), kill=False)
        self.report["final_rows"] = read_rows(self.db)
        require(self.report["final_rows"] == rows(self.state), "unexpected state after final shutdown")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="new or empty directory")
    cli.add_argument("--wasm", type=Path, required=True)
    args = cli.parse_args()
    args.rule = "confirmed"
    args.wasm = args.wasm.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        cli.error("--out must be new or empty")
    report = {"rule": args.rule, "wasm_sha256": digest(args.wasm),
              "sqlite_version": sqlite3.sqlite_version, "oracle_sha256": digest(PREVIOUS / "oracle.py"),
              "workload_sha256": digest(PREVIOUS / "workload.json"), "arms": {}}
    for arm in ARMS:
        arm_report = {"steps": []}
        report["arms"][arm] = arm_report
        try:
            PersistentTrial(args, arm, arm_report).run()
        except Exception as exc:
            arm_report.update(passed=False, failure=f"{type(exc).__name__}: {exc}")
        else:
            arm_report.update(passed=True)
        print(arm, "PASS" if arm_report["passed"] else arm_report["failure"], flush=True)
    schemas = [arm.get("schema") for arm in report["arms"].values()]
    report["same_schema"] = bool(schemas[0]) and all(schema == schemas[0] for schema in schemas)
    report["passed"] = report["same_schema"] and all(arm["passed"] for arm in report["arms"].values())
    path = args.out / "results.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(path)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
