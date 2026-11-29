"""Grade the three service arms with real writers, reopened rows and an embedded Wasm trap."""
import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import time


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PREVIOUS = HERE.parent / "reservation_runtime"
sys.path[:0] = [str(PREVIOUS), str(ROOT)]
from benchmarks.reservation_runtime.correctness import PersistentTrial, event_after
from client import Client
from examples.reservations.build import build
from oracle import reply, rows, transition
from replay import digest, read_rows, require


ARMS = ("ainpl-embedded", "ainpl", "python")
GUARDED_ACTOR = 19031
SOURCE = ROOT / "examples/reservations/policy.json"


def build_trap(binary, out):
    # Preserve both production bodies and examples. These extra entry checks
    # compile to Wasm unreachable on an otherwise valid public request.
    source = json.loads(SOURCE.read_text())
    predicate = f"actor != {GUARDED_ACTOR}"
    for name in ("book_result", "cancel_plan"):
        source["functions"][name]["contract"].setdefault("requires", []).append(predicate)
    trap_source = out / "trap-policy.json"
    trap_source.write_text(json.dumps(source, indent=2) + "\n")
    artifact = out / "trap-policy.wasm"
    return artifact, {"extra_requires_on_each_export": predicate, **build(binary, trap_source, artifact)}


def check_instance(snapshot, pid, *, loads, completed, on_instance):
    expected = {"starts": 0, "modules": loads, "instances": loads, "decisions": completed,
                "worker_pid": None, "engine_pid": pid, "instance_decisions": on_instance}
    require(all(snapshot[k] == v for k, v in expected.items()),
            f"unexpected embedded runtime counters: {snapshot}, expected {expected}")


class EmbeddedTrial(PersistentTrial):
    def runtime_counts(self):
        if self.arm != "ainpl-embedded":
            return super().runtime_counts()
        before = self.first.stats()
        check_instance(before, None, loads=0, completed=0, on_instance=None)
        key = (721, 315, 408)
        self.step("runtime_first_booking", ["book", *key])
        first = self.first.stats()
        check_instance(first, self.first.pid, loads=1, completed=1, on_instance=1)
        self.step("runtime_repeat_booking", ["book", *key])
        self.step("runtime_cancellation", ["cancel", *key, "--confirm"])
        final = self.first.stats()
        check_instance(final, self.first.pid, loads=1, completed=3, on_instance=3)
        self.steps.append({"step": "runtime_counters", "service_pid": self.first.pid,
                           "before": before, "after_first": first, "after_three": final})

    def check_command(self, label, peer, command):
        after, expected = transition(self.state, command, "confirmed")
        result = peer.call(command)
        self.check(label, {"pid": peer.pid, "command": command, **result}, expected, after)

    def check_trap(self, peer, command, export):
        started = time.monotonic_ns()
        result = peer.call(command)
        call = event_after(peer, "policy_call", started)
        diagnostic = event_after(peer, "policy_failure", started)
        require(call["function"] == export and call["at_ns"] <= diagnostic["at_ns"],
                f"unexpected trapping export or event order: {call}, {diagnostic}")
        require("unreachable" in diagnostic["detail"].lower(), f"unexpected trap: {diagnostic}")
        self.check(f"{export}_wasm_trap_rollback", {"pid": peer.pid, "command": command,
                   "call": call, "diagnostic": diagnostic, **result}, reply("policy_error"), self.state, code=1)

    def check_embedded_traps_and_reuse(self, trap):
        live = self.args.out / "audited-policy.wasm"
        shutil.copyfile(trap, live)
        with Client(self.arm, self.db, live, trace=True, binary=HERE / "audit_host.py") as host, \
             Client(self.arm, self.db, self.args.wasm) as rival:
            key = (1071, 37)
            held = (1071, 38)
            failed_book = ["book", *key, GUARDED_ACTOR]
            failed_cancel = ["cancel", *held, GUARDED_ACTOR, "--confirm"]
            self.check_command("rival_seeds_owned_hold", rival, ["book", *held, GUARDED_ACTOR])
            self.check_command("audited_host_warmup", host, ["book", 1072, 39, 804])
            self.check_trap(host, failed_book, "book_result")
            after_book = host.stats()
            check_instance(after_book, None, loads=1, completed=1, on_instance=None)
            self.check_command("other_writer_books_rolled_back_seat", rival, ["book", *key, 805])
            self.check_command("other_writer_releases_seat", rival, ["cancel", *key, 805, "--confirm"])
            self.check_trap(host, failed_cancel, "cancel_plan")
            after_cancel = host.stats()
            check_instance(after_cancel, None, loads=2, completed=1, on_instance=None)

            # Retry with the production artifact on the surviving host. Move
            # that file aside once loaded, then exercise both cached exports.
            shutil.copyfile(self.args.wasm, live)
            canonical_digest = digest(live)
            self.check_command("same_host_retries_failed_cancellation", host, failed_cancel)
            fresh = host.stats()
            check_instance(fresh, host.pid, loads=3, completed=2, on_instance=1)
            live.rename(live.with_suffix(".parked"))
            require(not live.exists(), "expected configured module path to be absent")
            self.check_command("cached_book_without_artifact", host, failed_book)
            self.check_command("cached_cancel_without_artifact", host, ["cancel", *key, GUARDED_ACTOR, "--confirm"])
            final = host.stats()
            check_instance(final, host.pid, loads=3, completed=4, on_instance=3)
            with Client(self.arm, self.db, live) as cold:
                denied = cold.call(failed_book)
                self.check("fresh_host_requires_absent_bytes", {"pid": cold.pid, "command": failed_book,
                           **denied}, reply("policy_error"), self.state, code=1)
        audit = json.loads(self.db.with_suffix(".audit.json").read_text())
        require(audit["pid"] == host.pid and audit["node_on_path"] is None
                and audit["blocked_launch_events"] == []
                and any("wasmtime" in name.lower() for name in audit["native_libraries"]),
                f"no native library evidence or unexpected child process attempt: {audit}")
        self.steps.append({"step": "embedded_host_audit", "audit": audit,
                           "trap_sha256": digest(trap), "reloaded_wasm_sha256": canonical_digest,
                           "after_booking_trap": after_book, "after_cancellation_trap": after_cancel,
                           "after_recovery": fresh, "after_parked_file_calls": final})
        self.report["final_rows"] = read_rows(self.db)
        require(self.report["final_rows"] == rows(self.state), "unexpected rows after embedded audit")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--wasm", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new or empty directory")
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    args.wasm = args.wasm.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("--out must be new or empty")
    args.rule = "confirmed"
    trap, fault_build = build_trap(args.binary, args.out)
    original = HERE.parent / "reservations"
    report = {"sqlite_version": sqlite3.sqlite_version, "wasm_sha256": digest(args.wasm),
              "trap_fixture": fault_build, "oracle_sha256": digest(original / "oracle.py"),
              "workload_sha256": digest(original / "workload.json"), "arms": {}}
    for arm in ARMS:
        arm_report = {"steps": []}
        report["arms"][arm] = arm_report
        try:
            trial = EmbeddedTrial(args, arm, arm_report)
            trial.run()
            if arm == "ainpl-embedded":
                trial.check_embedded_traps_and_reuse(trap)
        except Exception as exc:
            arm_report.update(passed=False, failure=f"{type(exc).__name__}: {exc}")
        else:
            arm_report.update(passed=True)
        print(arm, "PASS" if arm_report["passed"] else arm_report["failure"], flush=True)
    schemas = [a.get("schema") for a in report["arms"].values()]
    report["same_schema"] = bool(schemas[0]) and all(s == schemas[0] for s in schemas)
    report["passed"] = report["same_schema"] and all(a["passed"] for a in report["arms"].values())
    path = args.out / "results.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(path)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
