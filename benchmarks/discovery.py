#!/usr/bin/env python3
"""Run seeded cross-module policy discovery trials. See docs/discovery.md."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from adapters import wire
from discovery_project import Fixture, Project, grade
from run import ARMS, ROOT, external, measure


PROMPT = ("Wholesale quotes should accept a discount up to 90 percent instead of 80. "
          "Change the shared policy that governs wholesale quotes. Preserve lower discounts, the zero floor, "
          "the 80 percent retail checkout cap, and existing refund behavior. Keep every other implementation "
          "and all interfaces and contracts intact. On finish, report the complete set of functions that "
          "directly call the edited policy in the affected array, using the handles from your tools.")
TEXT_TOOLS = ["search(query) returns matching source lines {file,line,text}",
              "read(file) returns source text", "edit(file,old,new) replaces one unique substring"]
SEM_TOOLS = ["search_symbols(query) returns matching {id,name,kind,module?}",
             "inspect_symbol(id) returns the definition including body",
             "get_callers(id) returns an array of direct caller IDs",
             "replace_implementation(id,body) sets the whole expression"]


def envelope(arm, validation_feedback=False):
    textual = arm.endswith("-text")
    syntax = ("Python policy bodies are integer expressions with min, max and conditionals."
              if arm.startswith("python") else
              "AINPL uses @id(args) for calls, let x = value in expr, and if cond then yes else no.")
    return {"protocol": "discount-discovery-v1", "arm": arm, "prompt": PROMPT, "language": syntax,
            "tools": (TEXT_TOOLS if textual else SEM_TOOLS) + (
                ["validate() checks the current draft and returns {valid,diagnostics}"] if validation_feedback else []
            ) + ["finish(affected)"],
            "handles": "project file paths" if textual else "semantic entity IDs"}


def changed_cap(body):
    parts = re.subn(r"\b80\b", "90", body)
    if parts[1] != 1:
        raise ValueError("reference edit requires a single existing 80 percent cap")
    return parts[0]


def reference(arm, channel):
    """Start from business vocabulary and learn every handle from actual tool replies."""
    if arm.endswith("-text"):
        hits = (yield {"op": "search", "query": "quote"})["result"]
        files = {h["file"] for h in hits if h["file"].startswith(channel + "/")}
        (entry,) = sorted(files)
        source = (yield {"op": "read", "file": entry})["result"]
        if arm.startswith("python"):
            import_path, name = re.search(r"from ([\w.]+) import (\w+)", source).groups()
            target = import_path.replace(".", "/") + ".py"
            call = "result = " + name + "("
        else:
            key = re.search(r"@(\w+)\(", json.loads(source)["body"]).group(1)
            definitions = (yield {"op": "search", "query": f'"id": "{key}"'})["result"]
            (target,) = sorted({h["file"] for h in definitions})
            call = "@" + key + "("
        source = (yield {"op": "read", "file": target})["result"]
        body = (re.search(r"^    result = (.+)$", source, re.MULTILINE).group(1) if arm.startswith("python")
                else json.loads(source)["body"])
        references = (yield {"op": "search", "query": call})["result"]
        affected = sorted({hit["file"] for hit in references})
        yield {"op": "edit", "file": target, "old": body, "new": changed_cap(body)}
    else:
        hits = (yield {"op": "search_symbols", "query": "quote"})["result"]
        (entry,) = [h["id"] for h in hits if h["name"].startswith(channel + "_quote")]
        source = (yield {"op": "inspect_symbol", "id": entry})["result"]
        if arm.startswith("python"):
            name = source["body"].partition("(")[0]
            hits = (yield {"op": "search_symbols", "query": name})["result"]
            (target,) = [h["id"] for h in hits if h["name"] == name]
        else:
            target = re.search(r"@(\w+)\(", source["body"]).group(1)
        policy = (yield {"op": "inspect_symbol", "id": target})["result"]
        affected = (yield {"op": "get_callers", "id": target})["result"]
        yield {"op": "replace_implementation", "id": target, "body": changed_cap(policy["body"])}
    yield {"op": "finish", "affected": affected}


def checked_reference(stages, arm, inject_error):
    """Exercise validation at finish, optionally staging a bad edit and repairing it first."""
    action = next(stages)
    while action["op"] != "finish":
        if inject_error and action["op"] in ("edit", "replace_implementation"):
            invalid = "requested >= 0" if arm.startswith("python-") else "if requested < 90 then requested else"
            text = action["op"] == "edit"
            broken = {**action, ("new" if text else "body"): invalid}
            yield broken
            report = (yield {"op": "validate"})["result"]
            handle = action["file" if text else "id"]
            if report["valid"] or not any(d.get("entity") == handle for d in report["diagnostics"]):
                raise ValueError("validation did not diagnose the staged bad edit")
            if text:
                action = {**action, "old": invalid}
            inject_error = False
        action = stages.send((yield action))
    if inject_error:
        raise ValueError("reference omitted its deliberate invalid edit")
    report = (yield {"op": "validate"})["result"]
    if not report["valid"]:
        raise ValueError("repaired draft still has diagnostics: " + wire(report["diagnostics"]))
    yield action


def trial(args, arm, seed, noise, fanout, trace):
    feedback = getattr(args, "validation_feedback", False)
    task = envelope(arm, feedback)
    row = {"version": 1, "arm": arm, "seed": seed, "unrelated_functions": noise, "wholesale_callers": fanout,
           "driver": Path(args.driver).name if args.driver else args.baseline, "tool_calls": 0,
           "tool_errors": 0, "search_queries": 0, "search_hits": 0, "caller_queries": 0,
           "write_calls": 0, "prompt_bytes": measure(task), "action_bytes": 0, "response_bytes": 0}
    if feedback:
        row.update(validation_feedback=True, validation_calls=0, invalid_reports=0)
    transcript = []
    reads = set()

    def log(side, obj):
        if args.tokenizer:
            transcript.append((side, wire(obj) + "\n"))
        if trace:
            print(wire({"arm": arm, "seed": seed, "unrelated_functions": noise, "wholesale_callers": fanout,
                        "direction": side, "message": obj}), file=trace)

    fixture = Fixture(seed, noise, fanout, arm.startswith("python-"))
    with tempfile.TemporaryDirectory(prefix="ainpl-discovery-", dir=args.temp_dir) as temp:
        project = Project(arm, Path(temp), args.binary, fixture, validation_feedback=feedback)
        stages = (external(args.driver, task, args.driver_timeout) if args.driver else
                  iter([{"op": "finish", "affected": []}]) if args.baseline == "unchanged" else
                  reference(arm, "checkout" if args.baseline == "wrong-target" else "wholesale"))
        if feedback and not args.driver:
            stages = checked_reference(stages, arm, args.baseline == "validation-repair")
        log("prompt", task)
        start = time.monotonic()
        try:
            action = next(stages)
            while True:
                log("action", action)
                row["action_bytes"] += measure(action)
                op = action["op"]
                if op == "finish":
                    break
                if row["tool_calls"] >= args.max_calls:
                    raise ValueError("tool call budget exhausted")
                row["tool_calls"] += 1
                try:
                    result = project.apply(action)
                    reply = {"ok": True, "result": result}
                    if op in ("search", "search_symbols"):
                        row["search_queries"] += 1
                        row["search_hits"] += len(result)
                    elif op in ("read", "inspect_symbol"):
                        reads.add(action.get("id", action.get("file")))
                    elif op == "get_callers":
                        row["caller_queries"] += 1
                    elif op in ("edit", "replace_implementation"):
                        row["write_calls"] += 1
                    elif op == "validate" and feedback:
                        row["validation_calls"] += 1
                        row["invalid_reports"] += int(not result["valid"])
                except (KeyError, ValueError, TypeError, SyntaxError, OSError) as exc:
                    reply = {"ok": False, "error": str(exc)}
                    row["tool_errors"] += 1
                log("response", reply)
                row["response_bytes"] += measure(reply)
                if not reply["ok"] and not args.driver:
                    raise ValueError(reply["error"])
                action = stages.send(reply)
            row["interaction_ms"] = round(1000 * (time.monotonic() - start), 2)
            if args.driver and isinstance(action.get("usage"), dict):
                row["driver_reported_usage"] = action["usage"]
            row.update(grade(project, action.get("affected")))
        except (ValueError, TypeError, SyntaxError, OSError, KeyError, IndexError, AttributeError,
                RecursionError, subprocess.TimeoutExpired, StopIteration) as exc:
            row.update(success=False, error=str(exc))
        finally:
            if hasattr(stages, "close"):
                stages.close()
        row["unique_entities_read"] = len(reads)
        row["wall_ms"] = round(1000 * (time.monotonic() - start), 2)
    if args.tokenizer:
        done = subprocess.run([args.tokenizer], input=wire([s for _, s in transcript]),
                              text=True, check=True, capture_output=True, timeout=60)
        counts = json.loads(done.stdout)
        if len(counts) != len(transcript) or any(type(n) is not int or n < 0 for n in counts):
            raise ValueError("tokenizer returned invalid counts")
        row["once_encoded_wire_tokens"] = {side: sum(n for (tag, _), n in zip(transcript, counts) if tag == side)
                                          for side in ("prompt", "action", "response")}
    return row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    p.add_argument("--arms", nargs="+", choices=ARMS, default=ARMS)
    p.add_argument("--seeds", nargs="+", type=int, default=[19, 41])
    p.add_argument("--sizes", nargs="+", type=int, default=[0, 32], help="independent functions")
    p.add_argument("--fanouts", nargs="+", type=int, default=[1, 8], help="actual wholesale policy callers")
    driver = p.add_mutually_exclusive_group()
    driver.add_argument("--driver", help="local JSONL driver executable")
    driver.add_argument("--baseline", choices=["reference", "unchanged", "wrong-target", "validation-repair"],
                        default="reference")
    p.add_argument("--validation-feedback", action="store_true", help="expose validation of the current draft")
    p.add_argument("--max-calls", type=int, default=32)
    p.add_argument("--driver-timeout", type=float, default=120)
    p.add_argument("--trace", type=Path)
    p.add_argument("--tokenizer", help="local JSON-array encoder executable")
    p.add_argument("--temp-dir", type=Path, default=os.environ.get("TMPDIR"), help="parent directory of trial scratch")
    args = p.parse_args()
    args.binary = args.binary.resolve()
    if min(args.sizes) < 0 or min(args.fanouts) < 1 or args.driver_timeout <= 0 or args.max_calls < 0:
        p.error("expected nonnegative sizes, positive fan-outs and timeout, nonnegative call limit")
    if args.baseline == "validation-repair" and not args.validation_feedback:
        p.error("the validation-repair control needs --validation-feedback")
    good = True
    trace = args.trace.open("w", encoding="utf-8") if args.trace else None
    try:
        for seed in args.seeds:
            for noise in args.sizes:
                for fanout in args.fanouts:
                    for arm in args.arms:
                        row = trial(args, arm, seed, noise, fanout, trace)
                        print(wire(row), flush=True)
                        expected = bool(args.driver) or args.baseline in ("reference", "validation-repair")
                        good = good and row["success"] == expected
                        if args.baseline in ("wrong-target", "unchanged"):
                            # A broken driver or grader cannot count as a valid negative control.
                            checks = row.get("checks", {})
                            control = row.get("changed_entity_count") == int(args.baseline == "wrong-target")
                            good = good and control and checks.get("wholesale_behavior") is False
                            if args.baseline == "wrong-target":
                                good = good and checks.get("checkout_behavior") is False and checks.get("refund_behavior") is True
    finally:
        if trace:
            trace.close()
    return int(not good)


if __name__ == "__main__":
    sys.exit(main())
