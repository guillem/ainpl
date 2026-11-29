#!/usr/bin/env python3
"""Run the paired, offline benchmark. See docs/benchmark.md for the protocol."""

import argparse
import ast
import json
import os
import platform
import re
import select
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from adapters import Arm, python_source, wire
from fixtures import TASKS, cases, corpus

ROOT = Path(__file__).resolve().parents[1]
ARMS = ("python-text", "python-semantic", "ainpl-text", "ainpl-semantic")


def reference(task, arm, original, goal, answer):
    """A scripted interaction with privileged solution knowledge, for harness calibration."""
    spec = TASKS[task]
    names = {k: fn["name"] for k, fn in goal.items()}
    if arm.textual:
        for key in spec.inspect:
            yield {"op": "read", "file": key + arm.extension}
        for key in spec.affected:
            if original.get(key) != goal[key]:
                src = python_source(goal[key], names) if arm.python else arm.render(goal[key])
                yield {"op": "write", "file": key + arm.extension, "source": src}
    else:
        for key in spec.inspect:
            yield {"op": "inspect_symbol", "id": key}
        if task == "rename":
            yield {"op": "rename_symbol", "id": "floor", "name": "nonnegative"}
        elif task == "interface" and not arm.python and not arm.scoped_signatures:
            program = (yield {"op": "export_program"})["result"]
            for key in spec.affected:
                program["functions"][key].update(params=goal[key]["params"], body=goal[key]["body"])
            yield {"op": "import_program", "program": program}
        else:
            for key in spec.affected:
                fn = goal[key]
                if key not in original:
                    yield {"op": "create_function", "function": fn}
                elif original[key]["params"] != fn["params"] and arm.python:
                    yield {"op": "update_signature", "id": key, "params": fn["params"], "body": fn["body"]}
                else:
                    if original[key]["params"] != fn["params"]:
                        yield {"op": "update_signature", "id": key, "params": fn["params"], "returns": fn["returns"]}
                    yield {"op": "replace_implementation", "id": key, "body": fn["body"]}
    yield {"op": "finish", "answer": answer}


def external(executable, envelope, timeout):
    """External adapter reads one JSON object per line and writes one action at a time."""
    proc = subprocess.Popen([executable], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    pending = bytearray()
    try:
        reply = envelope
        while True:
            proc.stdin.write((wire(reply) + "\n").encode("utf-8"))
            proc.stdin.flush()
            deadline = time.monotonic() + timeout
            while b"\n" not in pending:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
                    raise ValueError("local driver response timed out")
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    raise ValueError("driver stopped before finish")
                pending.extend(chunk)
            line, _, pending = pending.partition(b"\n")
            action = json.loads(line)
            reply = yield action
    finally:
        proc.stdin.close()
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def definitions_match(key, actual, expected):
    fn = actual.get(key)
    ref = expected[key]
    if not fn:
        return False
    return all(fn.get(field) == ref[field] for field in ("id", "name", "module", "params", "returns", "contract", "tests"))


def check(arm, task, goal, answer):
    changed = arm.snapshot()
    out_of_scope = sorted(k for k in changed.keys() | arm.before.keys()
                          if k not in TASKS[task].affected and changed.get(k) != arm.before.get(k))
    definitions = arm.finalize()
    vectors = cases(task)
    checks = {"unrelated_unchanged": not out_of_scope,
              "identities": set(definitions) == set(goal),
              "interfaces_contracts": all(definitions_match(k, definitions, goal) for k in goal)}
    if task == "understand":
        checks["answer"] = answer == {"callee": "floor_zero", "value": 0} and type(answer.get("value")) is int
    if task in {"refactor", "extend", "interface", "rename"}:
        key = "billable" if task == "extend" else "charge"
        expected = goal["floor"]["name"]
        if arm.python:
            tree = ast.parse(changed[key])
            has_edge = any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == expected
                           for n in ast.walk(tree))
        else:
            has_edge = "floor" in re.findall(r"@([a-zA-Z_][a-zA-Z0-9_]*)\s*\(", definitions[key]["body"])
        checks["required_call_edge"] = has_edge
    actual_values = arm.execute(vectors, definitions)
    passes = sum(type(x) is type(expected) and x == expected for x, (_, _, expected) in zip(actual_values, vectors))
    checks["values"] = passes == len(vectors) == len(actual_values)
    return {"success": all(checks.values()), "checks": checks, "passed_values": passes, "total_values": len(vectors)}


def measure(obj):
    """Bytes in the normalized JSONL wire message, including the terminating LF."""
    return len(wire(obj).encode("utf-8")) + 1


TOOL_SCHEMAS = {
    "text": ["list()", "read(file)", "write(file,source)"],
    "python-semantic": ["inspect_symbol(id)", "create_function(function)", "replace_implementation(id,body)",
                        "rename_symbol(id,name)", "update_signature(id,params,body)"],
    "ainpl-semantic": ["inspect_symbol(id)", "create_function(function)", "replace_implementation(id,body)",
                       "rename_symbol(id,name)", "export_program()", "import_program(program)", "get_signature(id)",
                       "get_contract(id)", "get_dependencies(id)", "get_dependents(id)", "get_impact(id)", "search_symbols(query)"]
}


def trial(args, task, arm_name, count, trace):
    language = arm_name.split("-")[0]
    original = corpus(task, language, count)
    goal = corpus(task, language, count, solved=True)
    target = TASKS[task]
    toolset = TOOL_SCHEMAS["text" if arm_name.endswith("-text") else arm_name]
    scoped_signatures = arm_name == "ainpl-semantic" and args.native_signatures == "scoped"
    if scoped_signatures:
        toolset = toolset + ["update_signature(id,params,returns)"]
    envelope = {"protocol": 1, "arm": arm_name, "task": task, "prompt": target.prompt,
                "fixture_ids": ["floor", "charge", "billable"], "unrelated_functions": count,
                "tools": toolset + ["run(id,args)", "finish(answer?,usage?)"],
                "entity_shape": {"id": "string", "name": "string", "module": "main", "params": [{"name": "x", "ty": "int"}],
                                 "returns": "int", "body": "expression", "contract": {"requires": [], "ensures": []}, "tests": []}}
    row = {"version": 1, "arm": arm_name, "task": task, "unrelated_functions": count,
           "driver": Path(args.driver).name if args.driver else args.baseline, "tool_calls": 0,
           "tool_errors": 0, "action_bytes": 0, "response_bytes": 0, "prompt_bytes": measure(envelope),
           "python_version": platform.python_version(), "input_tokens": None, "output_tokens": None,
           "cost_usd": None}
    if scoped_signatures:
        row["native_signatures"] = "scoped"
    transcript = []
    def log(direction, value):
        if args.tokenizer:
            transcript.append((direction, wire(value) + "\n"))
        if trace:
            print(wire({"arm": arm_name, "task": task, "unrelated_functions": count,
                        "direction": direction, "message": value}), file=trace)

    with tempfile.TemporaryDirectory(prefix="ainpl-bench-") as temp:
        # Setup failures are harness failures. Never count them as task failures.
        arm = Arm(arm_name, Path(temp), args.binary, original, scoped_signatures)
        answer = {"callee": "floor_zero", "value": 0} if task == "understand" else None
        if args.driver:
            steps = external(args.driver, envelope, args.driver_timeout)
        elif args.baseline == "unchanged":
            steps = iter([{"op": "finish"}])
        else:
            steps = reference(task, arm, original, goal, answer)
        start = time.perf_counter()
        grade_start = None
        log("prompt", envelope)
        try:
            action = next(steps)
            while True:
                row["action_bytes"] += measure(action)
                log("action", action)
                if action["op"] == "finish":
                    answer = action.get("answer")
                    if args.driver and "usage" in action:
                        usage = action["usage"]
                        for field in ("input_tokens", "output_tokens"):
                            if type(usage.get(field)) is not int or usage[field] < 0:
                                raise ValueError("usage needs nonnegative integer input_tokens and output_tokens")
                            row[field] = usage[field]
                        if "cost_usd" in usage:
                            if type(usage["cost_usd"]) not in (int, float) or usage["cost_usd"] < 0:
                                raise ValueError("cost_usd must be a nonnegative number")
                            row["cost_usd"] = usage["cost_usd"]
                    break
                if row["tool_calls"] >= args.max_calls:
                    raise ValueError("tool call budget exceeded")
                row["tool_calls"] += 1
                try:
                    response = {"ok": True, "result": arm.perform(action)}
                except (KeyError, OSError, ValueError, SyntaxError, TypeError) as exc:
                    response = {"ok": False, "error": str(exc)}
                    row["tool_errors"] += 1
                row["response_bytes"] += measure(response)
                log("response", response)
                if not response["ok"] and not args.driver:
                    raise ValueError(response["error"])
                action = steps.send(response)
            grade_start = time.perf_counter()
            row.update(check(arm, task, goal, answer))
        except (KeyError, OSError, ValueError, SyntaxError, TypeError, subprocess.TimeoutExpired, StopIteration) as exc:
            row.update(success=False, error=str(exc))
        finally:
            if hasattr(steps, "close"):
                steps.close()
        end = time.perf_counter()
        row["interaction_ms"] = round(((grade_start or end) - start) * 1000, 2)
        row["grading_ms"] = round((end - grade_start) * 1000, 2) if grade_start else None
        row["wall_ms"] = round((end - start) * 1000, 2)
        if args.tokenizer:
            # Each message is encoded independently. Model conversation envelopes and
            # re-sent history are deliberately outside this one-pass wire measurement.
            payload = [s for _, s in transcript]
            process = subprocess.run([args.tokenizer], input=wire(payload), text=True,
                                     capture_output=True, check=True, timeout=60)
            counts = json.loads(process.stdout)
            if not isinstance(counts, list) or len(counts) != len(transcript) or any(
                    type(n) is not int or n < 0 for n in counts):
                raise ValueError("tokenizer must return one nonnegative integer per message")
            row["once_encoded_wire_tokens"] = {
                side: sum(n for (direction, _), n in zip(transcript, counts) if direction == side)
                for side in ("prompt", "action", "response")}
            row["tokenizer"] = Path(args.tokenizer).name
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target" / "debug" / "ainpl")
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=ARMS)
    parser.add_argument("--tasks", nargs="+", choices=TASKS, default=tuple(TASKS))
    parser.add_argument("--sizes", nargs="+", type=int, default=[0, 32], metavar="N")
    parser.add_argument("--native-signatures", choices=("snapshot", "scoped"), default="snapshot",
                        help="reproduce the v1 native toolset or also expose scoped signature updates")
    drivers = parser.add_mutually_exclusive_group()
    drivers.add_argument("--driver", help="trusted local JSONL adapter executable")
    drivers.add_argument("--baseline", choices=("reference", "unchanged"), default="reference")
    parser.add_argument("--max-calls", type=int, default=64)
    parser.add_argument("--driver-timeout", type=float, default=120, help="seconds to wait for a driver response")
    parser.add_argument("--tokenizer", help="local executable mapping a JSON array of messages to token counts")
    parser.add_argument("--trace", type=Path, help="write replayable wire messages to this JSONL file")
    args = parser.parse_args()
    args.binary = args.binary.resolve()
    if not args.driver and args.baseline == "reference" and args.max_calls < 1:
        parser.error("reference driver needs a positive call budget")
    if args.max_calls < 0 or min(args.sizes) < 0 or args.driver_timeout <= 0:
        parser.error("sizes and call limit must be nonnegative and driver timeout positive")
    if any(a.startswith("ainpl") for a in args.arms) and not args.binary.is_file():
        parser.error(f"missing {args.binary}; run cargo build --locked first or pass --binary")
    failed = 0
    trace = args.trace.open("w", encoding="utf-8") if args.trace else None
    try:
        for size in args.sizes:
            for task in args.tasks:
                for arm in args.arms:
                    row = trial(args, task, arm, size, trace)
                    print(wire(row), flush=True)
                    failed += not row["success"]
    finally:
        if trace:
            trace.close()
    # An unchanged run is the negative control. Any passing row warrants investigation.
    return int(failed != len(args.sizes) * len(args.tasks) * len(args.arms)) if args.baseline == "unchanged" else int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
