"""Matched discount projects and explicit controls for the tier-signature study."""

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1]
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))
from cap_review.fixture import canonical, program_hash, python_tree_hash, read_tree, write_tree
from discovery_project import opaque
from fixtures import function

SEEDS = (419, 683)
CONTROLS = ("unchanged", "missed-caller", "wrong-tier", "reference")
DIRECT = ("standard", "preferred", "dynamic")
CAPS = {"policy": 80, "checkout_policy": 100, "refund_policy": 80, "reporting": 7}
DEPENDENCIES = {"standard": "policy", "preferred": "policy", "dynamic": "policy",
                "relay": "dynamic", "checkout": "checkout_policy", "refund": "refund_policy"}


@dataclass
class TierFixture:
    seed: int
    program: dict
    files: dict
    roles: dict
    symbols: dict

    @property
    def target_id(self):
        return self.roles["policy"]

    @property
    def target_symbol(self):
        return self.symbols[self.target_id]

    @property
    def target_file(self):
        return self.target_symbol.split(".")[0] + ".py"

    @property
    def caller_ids(self):
        return sorted(self.roles[r] for r in DIRECT)

    @property
    def caller_symbols(self):
        return sorted(self.symbols[k] for k in self.caller_ids)

    @property
    def transitive_ids(self):
        return [self.roles["relay"]]

    @property
    def transitive_symbols(self):
        return [self.symbols[self.roles["relay"]]]


def project_symbols(seed):
    # Stable seeded sorting assigns neutral policy names independently of role.
    tags = sorted(("harbor", "meadow", "ridge"), key=lambda name: opaque(seed, name))
    return {
        "policy": "pricing.discount_limit_" + tags[0],
        "checkout_policy": "pricing.discount_limit_" + tags[1],
        "refund_policy": "pricing.discount_limit_" + tags[2],
        "standard": "wholesale.standard_order_quote",
        "preferred": "partners.preferred_order_quote",
        "dynamic": "accounts.wholesale_account_quote",
        "relay": "invoices.wholesale_invoice_quote",
        "checkout": "checkout.checkout_quote",
        "refund": "refunds.refund_quote",
        "reporting": "reporting.audit_bucket",
    }


def examples(role, migrated):
    if role in CAPS:
        cap = CAPS[role]
        case_name = "legacy standard discount" if role == "policy" else "high request"
        cases = [("negative request", [-4], 0), ("at cap", [cap], cap),
                 (case_name, [95], min(95, cap))]
        if role == "policy" and migrated:
            for _, args, _ in cases:
                args.append(False)
    else:
        takes_flag = role in ("dynamic", "relay")
        cases = [("negative request", [-4, True] if takes_flag else [-4], 100),
                 ("ordinary payable", [35, False] if takes_flag else [35], 65)]
    return [{"name": name, "args": args, "expected": expected} for name, args, expected in cases]


def expressions(role, ids, symbols, control):
    migrated = control != "unchanged"
    if role in CAPS:
        tiered = role == "policy" and migrated
        native_cap = "if preferred then 90 else 80" if tiered else str(CAPS[role])
        py_cap = "90 if preferred else 80" if tiered else str(CAPS[role])
        return (f"let cap = {native_cap} in if requested < 0 then 0 else if requested > cap then cap else requested",
                f"min({py_cap}, max(0, requested))")
    callee = DEPENDENCIES[role]
    args = "requested"
    if role == "relay":
        args += ", preferred"
    elif role in DIRECT and migrated:
        if not (role == "preferred" and control == "missed-caller"):
            flag = {"standard": "false", "preferred": "true", "dynamic": "preferred"}[role]
            if role == "dynamic" and control == "wrong-tier":
                flag = "false"
            args += ", " + flag
    prefix = "" if role == "relay" else "100 - "
    py_args = args.replace("false", "False").replace("true", "True")
    return f"{prefix}@{ids[callee]}({args})", f"{prefix}{symbols[callee]}({py_args})"


def build_project(seed, control):
    if seed not in SEEDS or control not in CONTROLS:
        raise ValueError(f"unknown seed or control: {seed}, {control}")
    symbols = project_symbols(seed)
    ids = {role: opaque(seed, symbol) for role, symbol in symbols.items()}
    modules, fns, blocks, imports = {}, {}, {}, {}
    migrated = control != "unchanged"
    for role, symbol in symbols.items():
        module, name = symbol.split(".")
        mid = opaque(seed, module, "m")
        modules[mid] = {"id": mid, "name": module}
        params = [{"name": "requested", "ty": "int"}]
        if role in ("dynamic", "relay") or (role == "policy" and migrated):
            params.append({"name": "preferred", "ty": "bool"})
        native, python = expressions(role, ids, symbols, control)
        floor = 0 if role in CAPS else 100
        checks = ["result >= 0", "result <= 100", f"requested >= 0 || result == {floor}"]
        key = ids[role]
        fn = function(key, name, native, ensures=checks)
        fn.update(module=mid, params=params, tests=examples(role, migrated))
        fns[key] = fn

        formals = ", ".join(p["name"] + ": " + p["ty"] for p in params)
        lines = [f"def {name}({formals}) -> int:", "    result = " + python]
        lines.extend("    assert " + clause.replace(" || ", " or ") for clause in checks)
        lines.append("    return result")
        blocks.setdefault(module, []).append("\n".join(lines))
        if role in DEPENDENCIES:
            imports.setdefault(module, set()).add(symbols[DEPENDENCIES[role]].split(".")[0])

    files = {}
    for module, definitions in blocks.items():
        header = "\n".join("import " + dep for dep in sorted(imports.get(module, ())))
        files[module + ".py"] = (header + "\n\n\n" if header else "") + "\n\n\n".join(definitions) + "\n"
    tests = ["import unittest"] + ["import " + module for module in sorted(blocks)]
    tests += ["", "", "class PublicExamples(unittest.TestCase):"]
    for role, symbol in symbols.items():
        fn = fns[ids[role]]
        tests.append(f"    def test_{fn['name']}(self) -> None:")
        for case in fn["tests"]:
            args_text = ", ".join(repr(arg) for arg in case["args"])
            tests.append(f"        self.assertEqual({symbol}({args_text}), {case['expected']})")
        tests.append("")
    files["test_public.py"] = "\n".join(tests) + "\n"
    return TierFixture(seed, {"modules": modules, "functions": fns}, files, ids,
                       {ids[role]: symbol for role, symbol in symbols.items()})


def make_fixture(seed):
    return build_project(seed, "unchanged")


def control_candidate(fixture, arm, kind):
    """Generate explicit control edits separately from any grading expectations."""
    project = build_project(fixture.seed, kind)
    if arm == "ainpl":
        return project.program
    if arm == "python":
        return project.files
    raise ValueError(f"unsupported arm {arm}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, choices=SEEDS, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new directory for the original projects")
    opts = parser.parse_args()
    fixture = make_fixture(opts.seed)
    opts.out.mkdir(parents=True, exist_ok=False)
    (opts.out / "program.json").write_bytes(canonical(fixture.program) + b"\n")
    write_tree(opts.out / "sources", fixture.files)
    print(json.dumps({"seed": opts.seed, "program_hash": program_hash(fixture.program),
                      "python_tree_hash": python_tree_hash(fixture.files)}))
