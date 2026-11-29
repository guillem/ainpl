"""Run the frozen workload against fresh local databases via the service CLI."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, ExitStack

from oracle import State, reply, rows, transition


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORKLOAD = json.loads((HERE / "workload.json").read_text())
COMMIT_CONTROL = json.loads((HERE / "commit_control.json").read_text())


class Mismatch(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Mismatch(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows(db):
    # Reopen with an independent read-only connection, including after failed requests.
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as reader:
        return [list(row) for row in reader.execute(
            "SELECT performance, seat, owner FROM reservations ORDER BY performance, seat"
        )]


def observation(command, pid, returncode, stdout):
    try:
        body = json.loads(stdout)
    except ValueError:
        body = {"invalid_service_output": stdout}
    return {"command": command, "pid": pid, "exit": returncode, "reply": body}


def trace_entries(path):
    # SQLite is still executing in another process while we tail this private file.
    complete = path.read_bytes().split(b"\n")[:-1]
    return [json.loads(line) for line in complete if line.startswith(b"{")]


def terminate(process):
    if process.poll() is None:
        process.kill()
    process.wait()
    if process.stdout:
        process.stdout.close()


class Trial:
    def __init__(self, args, arm, report):
        self.args = args
        self.arm = arm
        self.report = report
        self.db = args.out / (arm + ".sqlite3")
        self.state: State = {}
        self.steps = report["steps"]

    def cli(self, command, trace=False):
        argv = [sys.executable, "-B", str(self.args.service), "--arm", self.arm,
                "--db", str(self.db)]
        if self.arm == "ainpl":
            argv += ["--wasm", str(self.args.wasm)]
        if trace:
            argv.append("--trace")
        return argv + [str(value) for value in command]

    def call(self, command):
        with subprocess.Popen(self.cli(command), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True) as process:
            try:
                stdout, stderr = process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
        result = observation(command, process.pid, process.returncode, stdout)
        if stderr:
            result["stderr"] = stderr
        return result

    def check(self, label, actual, expected_reply, after, code=0):
        persisted = read_rows(self.db)
        self.steps.append({"step": label, **actual, "expected_reply": expected_reply,
                           "expected_exit": code, "rows": persisted,
                           "expected_rows": rows(after)})
        require(actual["exit"] == code and actual["reply"] == expected_reply
                and persisted == rows(after), f"{label}: reply/exit/rows mismatch")
        self.state = after

    def step(self, label, command):
        after, expected = transition(self.state, command, self.args.rule)
        self.check(label, self.call(command), expected, after)

    def initialize(self):
        self.check("init", self.call(["init"]), reply("ready"), {})
        with closing(sqlite3.connect(self.db)) as connection:
            info = list(connection.execute("PRAGMA table_info(reservations)"))
            sql = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='reservations'"
            ).fetchone()[0]
            pk = [column[1] for column in sorted(info, key=lambda c: c[5]) if column[5]]
            self.report["schema"] = {"sql": sql, "primary_key": pk}
            require(pk == WORKLOAD["key"], f"expected compound primary key, found {pk}")

    def contended(self, name, requests, expect_timeout=False):
        # An independent real write transaction prevents either child from completing
        # its BEGIN. Its unlock is the only synchronization intervention in the service.
        commands = [["book", *request] for request in requests]
        record = {"step": name, "database": self.db.name, "blocker_pid": os.getpid(),
                  "requests": commands}
        self.steps.append(record)
        with ExitStack() as stack:
            blocker = stack.enter_context(closing(sqlite3.connect(self.db, isolation_level=None)))
            blocker.execute("BEGIN IMMEDIATE")
            record["locked_ns"] = time.monotonic_ns()
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=self.args.out)))
            processes = []
            paths = []
            for index, command in enumerate(commands):
                path = temp / str(index)
                writer = stack.enter_context(path.open("wb"))
                child = subprocess.Popen(self.cli(command, trace=True), stdout=subprocess.PIPE,
                                         stderr=writer, text=True)
                stack.callback(terminate, child)
                processes.append(child)
                paths.append(path)
            until = time.monotonic() + 10
            while True:
                logs = [trace_entries(path) for path in paths]
                if all(any(e.get("event") == "begin_immediate" for e in log) for log in logs):
                    break
                if any(p.poll() is not None for p in processes) or time.monotonic() >= until:
                    raise Mismatch(f"{name}: clients did not reach barrier: " +
                                   repr([p.read_text() for p in paths]))
                time.sleep(0.003)
            record["traces"] = logs
            pids = [p.pid for p in processes]
            require(len(set(pids + [os.getpid()])) == len(pids) + 1, "expected distinct PIDs")
            observed_ns = time.monotonic_ns()
            for child, log in zip(processes, logs):
                connection = next(entry for entry in log if entry["event"] == "connection")
                begin = next(entry for entry in log if entry["event"] == "begin_immediate")
                db_path = next((connection.get(k) for k in ("database", "db", "path", "database_path")
                                if connection.get(k)), None)
                require(db_path and Path(db_path).resolve() == self.db,
                        f"{name}: unexpected client database {db_path}")
                require(connection["pid"] == begin["pid"] == child.pid, "trace PID mismatch")
                require(record["locked_ns"] <= begin["at_ns"] <= observed_ns,
                        "BEGIN trace outside lock interval")
                require(connection["sqlite_version"] == sqlite3.sqlite_version and all(
                    connection.get(k) == v for k, v in WORKLOAD["database"].items()
                ), f"{name}: unexpected connection settings: {connection}")
            require(all(p.poll() is None for p in processes), "client exited under barrier")
            record["observed_all_alive_ns"] = observed_ns
            if expect_timeout:
                processes[0].wait(timeout=8)
                record["exit_observed_under_lock_ns"] = time.monotonic_ns()
            record["release_started_ns"] = time.monotonic_ns()
            blocker.execute("COMMIT")
            record["released_ns"] = time.monotonic_ns()
            actual = []
            for child, command in zip(processes, commands):
                stdout, _ = child.communicate(timeout=10)
                actual.append(observation(command, child.pid, child.returncode, stdout))
        record["clients"] = actual
        persisted = read_rows(self.db)
        record["rows"] = persisted
        if expect_timeout:
            expected = reply("busy")
            begin = next(entry for entry in logs[0] if entry["event"] == "begin_immediate")
            elapsed_ms = (record["exit_observed_under_lock_ns"] - begin["at_ns"]) / 1_000_000
            record.update(expected_reply=expected, expected_exit=75, expected_rows=rows(self.state),
                          begin_to_observed_exit_ms=elapsed_ms)
            require(actual[0]["exit"] == 75 and actual[0]["reply"] == expected
                    and persisted == rows(self.state) and elapsed_ms >= 1450,
                    "expected busy response after real SQLite timeout, without state change")
            return
        # Enumerate both possible serial results. Each independently observed reply
        # must fit the same ordering as the final committed state.
        for order in itertools.permutations(range(len(commands))):
            after = self.state
            matches = True
            for index in order:
                after, expected = transition(after, commands[index], self.args.rule)
                matches &= actual[index]["exit"] == 0 and actual[index]["reply"] == expected
            if matches and persisted == rows(after):
                self.state = after
                record["matching_serial_order"] = list(order)
                return
        raise Mismatch(f"{name}: complete replies and rows fit no serial ordering")

    def same_seat_history(self, requests):
        performance, seat, first = requests[0]
        second = requests[1][2]
        key = (performance, seat)
        winner = self.state[key]
        loser = second if winner == first else first
        commands = {
            "show": ["show", *key],
            "book_winner": ["book", *key, winner],
            "book_loser": ["book", *key, loser],
            "cancel_loser_confirmed": ["cancel", *key, loser, "--confirm"],
            "cancel_owner_unconfirmed": ["cancel", *key, winner],
            "cancel_owner_confirmed_if_still_held": ["cancel", *key, winner, "--confirm"],
            "cancel_loser_absent": ["cancel", *key, loser],
            "cancel_previous_owner_confirmed": ["cancel", *key, winner, "--confirm"],
        }
        for name in WORKLOAD["history_after_same_seat"]:
            if name == "cancel_owner_confirmed_if_still_held" and key not in self.state:
                continue
            self.step(name, commands[name])
        return key, winner

    def constraint_after_restart(self, key, different_owner):
        # No service client remains alive. This new connection bypasses the application.
        with closing(sqlite3.connect(self.db)) as writer:
            try:
                writer.execute("INSERT INTO reservations(performance,seat,owner) VALUES(?,?,?)",
                               (*key, different_owner))
            except sqlite3.IntegrityError as err:
                observed = str(err)
                require("UNIQUE constraint failed" in observed, f"unexpected constraint {err}")
            else:
                raise Mismatch("SQLite accepted duplicate seat without an application")
        persisted = read_rows(self.db)
        self.steps.append({"step": "direct_duplicate_after_reopen", "attempt": [*key, different_owner],
                           "sqlite_error": observed, "rows": persisted})
        require(persisted == rows(self.state), "duplicate changed persisted state")

    def storage_fault(self):
        request = WORKLOAD["storage_book"]
        command = ["book", *request]
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("""CREATE TRIGGER injected_abort AFTER INSERT ON reservations
                BEGIN SELECT RAISE(ABORT,'injected storage failure'); END""")
        self.check("storage_abort", self.call(command), reply("storage_error"), self.state, code=1)
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("DROP TRIGGER injected_abort")
        self.step("storage_retry", command)

    def commit_fault(self):
        request = COMMIT_CONTROL["request"]
        command = ["book", *request]
        with closing(sqlite3.connect(self.db, isolation_level=None)) as writer:
            writer.executescript("""
                PRAGMA foreign_keys=ON;
                CREATE TABLE fault_parent (id INTEGER PRIMARY KEY);
                CREATE TABLE fault_child (id INT REFERENCES fault_parent(id)
                                          DEFERRABLE INITIALLY DEFERRED);
                CREATE TRIGGER deferred_failure AFTER INSERT ON reservations
                  BEGIN INSERT INTO fault_child VALUES(NEW.owner); END;
                BEGIN IMMEDIATE;
            """)
            writer.execute("INSERT INTO reservations(performance,seat,owner) VALUES(?,?,?)", request)
            try:
                writer.execute("COMMIT")
            except sqlite3.IntegrityError as err:
                require("FOREIGN KEY" in str(err), f"unexpected COMMIT failure {err}")
                self.steps.append({"step": "independent_deferred_fk_probe",
                                   "insert": "completed", "commit_error": str(err)})
                writer.execute("ROLLBACK")
            else:
                raise Mismatch("injected deferred foreign key allowed COMMIT")
        self.check("commit_failure", self.call(command), reply("storage_error"), self.state, code=1)
        with closing(sqlite3.connect(self.db)) as reader:
            require(reader.execute("SELECT count(*) FROM fault_child").fetchone()[0] == 0,
                    "failed transaction persisted a child row")
            reader.executescript("DROP TRIGGER deferred_failure; DROP TABLE fault_child; "
                                 "DROP TABLE fault_parent;")
        self.step("commit_failure_retry", command)

    def run(self):
        self.initialize()
        if self.args.case == "owner-confirmation":
            request = WORKLOAD["confirmation_control"]
            self.step("book_first", ["book", *request])
            self.step("owner_cancel_without_confirmation", ["cancel", *request])
            return
        for name, requests in WORKLOAD["races"].items():
            self.contended(name, requests)
            if name == "same_seat":
                key, old_owner = self.same_seat_history(requests)
                self.constraint_after_restart(key, old_owner)
        locked = WORKLOAD["locked_book"]
        self.contended("until_timeout", [locked], expect_timeout=True)
        self.step("retry_after_busy", ["book", *locked])
        self.storage_fault()
        self.commit_fault()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", type=Path, default=ROOT / "examples/reservations/service.py")
    parser.add_argument("--wasm", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rule", required=True, choices=["initial", "confirmed"])
    parser.add_argument("--case", choices=["all", "owner-confirmation"], default="all")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("--out must be a new or empty directory")
    args.service, args.wasm = args.service.resolve(), args.wasm.resolve()
    result = {
        "rule": args.rule, "case": args.case, "sqlite_version": sqlite3.sqlite_version,
        "python": sys.version, "service_sha256": digest(args.service),
        "wasm_sha256": digest(args.wasm), "workload_sha256": digest(HERE / "workload.json"),
        "commit_control_sha256": digest(HERE / "commit_control.json"), "arms": {},
    }
    passed = True
    for arm in ("ainpl", "python"):
        report = {"steps": []}
        result["arms"][arm] = report
        try:
            Trial(args, arm, report).run()
        except (Mismatch, OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as err:
            report.update(passed=False, failure=str(err))
            passed = False
        else:
            report.update(passed=True)
    schemas = [r.get("schema") for r in result["arms"].values()]
    result["same_schema"] = bool(schemas[0]) and schemas[0] == schemas[1]
    result["passed"] = passed and result["same_schema"]
    path = args.out / "results.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    for arm, report in result["arms"].items():
        print(arm, "PASS" if report["passed"] else "FAIL " + report["failure"],
              f"({len(report['steps'])} observations)")
    print(path)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
