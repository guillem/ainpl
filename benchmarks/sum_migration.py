#!/usr/bin/env python3
"""Compare scoped and snapshot migrations of an integer sentinel to a nominal optional type."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from batch import wire

ROOT = Path(__file__).resolve().parents[1]
OPTION = {"id": "credit_option", "name": "OptionalCredit", "module": "main",
          "cases": [{"id": "absent", "name": "Absent"}, {"id": "credit", "name": "Credit", "payload": "int"}]}


class Session:
    def __init__(self, process):
        self.process = process
        self.phase = None
        self.metrics = {}

    def call(self, op, **fields):
        request = wire({"op": op, **fields})
        self.process.stdin.write(request)
        self.process.stdin.flush()
        response = self.process.stdout.readline()
        if self.phase:
            counts = self.metrics.setdefault(self.phase, {"calls": 0, "request_bytes": 0, "response_bytes": 0})
            counts["calls"] += 1
            counts["request_bytes"] += len(request)
            counts["response_bytes"] += len(response)
        reply = json.loads(response)
        if not reply["ok"]:
            raise RuntimeError(f"{op} failed: {reply['error']}")
        return reply["result"]


def function(key, body, returns="int", param="x", ty="int"):
    return {"id": key, "name": key, "module": "main", "params": [{"name": param, "ty": ty}],
            "returns": returns, "body": body}


def setup(session, unrelated):
    session.call("init")
    tx = session.call("begin_transaction")["tx"]
    session.call("create_type", tx=tx, declaration=OPTION)
    functions = [
        function("lookup", "if x < 0 then -1 else x"),
        function("credit_or_zero", "let amount = @lookup(x) in if amount < 0 then 0 else amount"),
        function("has_credit", "@lookup(x) >= 0", "bool"),
        function("receipt_amount", "@credit_or_zero(x)"),
        function("display_status", "if @has_credit(x) then 1 else 0"),
        function("is_present", "match entry { #absent() => false, #credit(n) => true }",
                 "bool", param="entry", ty="credit_option"),
    ]
    functions[1]["contract"] = {"ensures": ["result >= 0"]}
    functions[1]["tests"] = [{"name": "missing balance defaults to zero", "args": [-4], "expected": 0}]
    functions[2]["tests"] = [{"name": "zero balance is present", "args": [0], "expected": True}]
    functions.extend(function(f"stat_{i:04d}", f"if x >= {i} then {i} else x") for i in range(unrelated))
    session.call("apply_edits", tx=tx, edits=[{"op": "create_function", "function": fn} for fn in functions])
    session.call("commit_transaction", tx=tx)
    return session.call("export_program")


def grade(session, before, after):
    changed = {k for k in after["functions"] if before["functions"].get(k) != after["functions"][k]}
    if changed != {"lookup", "credit_or_zero", "has_credit"} or set(before["functions"]) != set(after["functions"]):
        raise ValueError(f"unexpected changed functions {sorted(changed)}")
    if before["modules"] != after["modules"] or before["types"] != after["types"]:
        raise ValueError("migration changed an existing type, constructor or module")
    for key in changed:
        allowed = {"body", "returns"} if key == "lookup" else {"body"}
        original = before["functions"][key]
        actual = after["functions"][key]
        if {k:v for k,v in actual.items() if k not in allowed} != {k:v for k,v in original.items() if k not in allowed}:
            raise ValueError(f"migration changed stable identity or public fields of {key}")
    if after["functions"]["lookup"]["returns"] != OPTION["id"]:
        raise ValueError("lookup retained sentinel interface")

    return grade_values(session, typed_boundary=True)


def grade_values(session, typed_boundary):
    checks = []
    for x in (-2147483648, -514, -1, 0, 1, 47, 2147483647):
        present = x >= 0
        typed = {"case": "credit", "payload": x} if present else {"case": "absent"}
        checks.extend([("lookup", [x], typed if typed_boundary else (x if present else -1)), ("credit_or_zero", [x], max(0, x)),
                       ("has_credit", [x], present), ("receipt_amount", [x], max(0, x)),
                       ("display_status", [x], int(present)), ("is_present", [typed], present)])
    for name, args, expected in checks:
        value = session.call("run", id=name, args=args)
        if json.dumps(value, sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError(f"{name}{args}: expected {expected}, got {value}")
    return len(checks)


def trial(args, size, mode, repair):
    with tempfile.TemporaryDirectory(prefix="ainpl-sum-migration-", dir=args.temp_dir) as root, subprocess.Popen(
        [args.binary, "--store", root, "api"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as process:
        session = Session(process)
        try:
            before = setup(session, size)
            baseline_checks = grade_values(session, typed_boundary=False)
            session.phase = "transaction"
            opened = session.call("begin_transaction")
            tx = opened["tx"]
            session.phase = "context"
            if mode == "snapshot":
                program = session.call("export_program", tx=tx)
                origin = program["functions"]["lookup"]
                declaration = program["types"]["credit_option"]
                caller_defs = [fn for fn in program["functions"].values() if "@lookup(" in fn["body"]]
            else:
                origin = session.call("inspect_symbol", tx=tx, id="lookup")
                declaration = session.call("inspect_symbol", tx=tx, id="credit_option")
                callers = session.call("get_callers", tx=tx, id="lookup")
                caller_defs = [session.call("inspect_symbol", tx=tx, id=key) for key in callers]

            if origin["returns"] != "int" or {f["id"] for f in caller_defs} != {"credit_or_zero", "has_credit"}:
                raise ValueError("unexpected starting interface or caller graph")
            (missing,) = [c["id"] for c in declaration["cases"] if c.get("payload") is None]
            (found,) = [c["id"] for c in declaration["cases"] if c.get("payload") == "int"]
            tagged = f"if x < 0 then #{missing}() else #{found}(x)"
            replacements = {}
            for fn in caller_defs:
                absent, present = ("0", "n") if fn["returns"] == "int" else ("false", "true")
                replacements[fn["id"]] = f"match @lookup(x) {{ #{missing}() => {absent}, #{found}(n) => {present} }}"
            missed = "has_credit" if repair else None
            first = {key: body for key, body in replacements.items() if key != missed}
            session.phase = "edit"
            if mode == "snapshot":
                program["functions"]["lookup"].update(returns=declaration["id"], body=tagged)
                for key, body in first.items():
                    program["functions"][key]["body"] = body
                session.call("import_program", tx=tx, program=program)
            else:
                edits = [{"op": "update_signature", "id": "lookup", "params": origin["params"], "returns": declaration["id"]},
                         {"op": "replace_implementation", "id": "lookup", "body": tagged}]
                edits.extend({"op": "replace_implementation", "id": key, "body": body} for key, body in first.items())
                session.call("apply_edits", tx=tx, edits=edits)
            diagnostics = []
            if repair:
                session.phase = "repair"
                report = session.call("validate", tx=tx)
                diagnostics = [{k: d[k] for k in ("code", "entity", "location", "expected", "actual") if k in d}
                               for d in report["diagnostics"]]
                errors = {d["entity"] for d in report["diagnostics"] if d["code"] == "E_TYPE"}
                if report["valid"] or errors != {missed}:
                    raise ValueError(f"missed caller produced unexpected diagnostics: {report}")
                # Independent observation of HEAD is grading; exclude it from the exchange.
                session.phase = None
                if session.call("head")["revision"] != opened["base"] or session.call("run", id="lookup", args=[-1]) != -1:
                    raise ValueError("failed draft modified committed sentinel behavior")
                session.phase = "repair"
                if mode == "snapshot":
                    # The original working snapshot is still in the driver's context.
                    program["functions"][missed]["body"] = replacements[missed]
                    session.call("import_program", tx=tx, program=program)
                else:
                    session.call("replace_implementation", tx=tx, id=missed, body=replacements[missed])
            session.phase = "transaction"
            revision = session.call("commit_transaction", tx=tx)["revision"]
            session.phase = None
            after = session.call("export_program")
            checks = grade(session, before, after)
            metrics = session.metrics
            return {"mode": mode, "repair": repair, "unrelated_functions": size, "revision": revision,
                    "phases": metrics, "calls": sum(p["calls"] for p in metrics.values()),
                    "wire_bytes": sum(p["request_bytes"] + p["response_bytes"] for p in metrics.values()),
                    "diagnostics": diagnostics, "baseline_values": baseline_checks, "graded_values": checks, "success": True}
        finally:
            process.stdin.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    p.add_argument("--sizes", nargs="+", type=int, default=[0, 32])
    p.add_argument("--temp-dir", type=Path)
    args = p.parse_args()
    args.binary = args.binary.resolve()
    if min(args.sizes) < 0:
        p.error("unrelated function counts must be nonnegative")
    for size in args.sizes:
        hashes = set()
        for mode in ("snapshot", "scoped"):
            for repair in (False, True):
                row = trial(args, size, mode, repair)
                hashes.add(row["revision"])
                print(json.dumps(row, separators=(",", ":")), flush=True)
        if len(hashes) != 1:
            raise ValueError(f"migration modes yielded different revisions at size {size}")


if __name__ == "__main__":
    main()
