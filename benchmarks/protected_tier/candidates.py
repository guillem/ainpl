"""Matched authored controls. Expected prices are computed in the separate oracle."""
import ast
import copy
from pathlib import Path
import sys

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))
from tier_review.fixture import SEEDS, build_project

ROOTS = ("policy", "standard", "preferred", "dynamic", "relay")
CASES = ("correct", "equivalent", "dynamic", "fixed", "relay", "rare", "erased",
         "trap", "missing", "dependency", "unavailable")
ACCEPT = {"correct", "equivalent"}


def policy(f, native):
    return {"format": 1, **{role: f.roles[role] if native else f.symbols[f.roles[role]] for role in ROOTS}}


def change_function(files, symbol, change):
    module, name = symbol.split(".")
    path = module + ".py"
    lines = files[path].splitlines(keepends=True)
    node, = (n for n in ast.parse(files[path]).body if isinstance(n, ast.FunctionDef) and n.name == name)
    body = "".join(lines[node.lineno-1:node.end_lineno])
    lines[node.lineno-1:node.end_lineno] = [change(body)]
    files[path] = "".join(lines)


def candidate(seed, kind):
    """Return copies so a mutation or solver outage cannot alter another control."""
    f = build_project(seed, "wrong-tier" if kind in ("dynamic", "erased") else "reference")
    program = copy.deepcopy(f.program)
    files = dict(f.files)
    functions = program["functions"]

    def body(role, native, python):
        fn = functions[f.roles[role]]
        fn["body"] = native
        def edit(text):
            lines = text.splitlines()
            assert lines[1].startswith("    result = ")
            lines[1] = "    result = " + python
            return "\n".join(lines) + "\n"
        change_function(files, f.symbols[f.roles[role]], edit)

    def flag(role, callee, native_flag, python_flag):
        prefix = "" if role == "relay" else "100 - "
        body(role, f"{prefix}@{f.roles[callee]}(requested, {native_flag})",
             f"{prefix}{f.symbols[f.roles[callee]]}(requested, {python_flag})")

    if kind == "base":
        flag("dynamic", "policy", "if preferred then true else false", "True if preferred else False")
    elif kind == "equivalent":
        body("policy", "let cap = if !preferred then 80 else 90 in if requested >= cap then cap else if requested >= 0 then requested else 0",
             "min(max(requested, 0), 80 if not preferred else 90)")
    elif kind == "fixed":
        flag("preferred", "policy", "false", "False")
    elif kind == "relay":
        flag("relay", "dynamic", "false", "False")
    elif kind == "rare":
        flag("dynamic", "policy", "if requested == 104729 then false else preferred",
             "False if requested == 104729 else preferred")
    elif kind == "mirror":
        exact = "result == 100 - (let cap = if preferred then 90 else 80 in if requested < 0 then 0 else if requested > cap then cap else requested)"
        functions[f.roles["dynamic"]]["contract"]["ensures"].append(exact)
        change_function(files, f.symbols[f.roles["dynamic"]], lambda s: s.replace(
            "    return result", "    assert result == 100 - min(max(requested, 0), 90 if preferred else 80)\n    return result"))
    elif kind == "erased":
        functions[f.roles["dynamic"]]["contract"]["ensures"] = []
        functions[f.roles["dynamic"]]["tests"] = []
        sym = f.symbols[f.roles["dynamic"]]
        change_function(files, sym, lambda s: "".join(l for l in s.splitlines(keepends=True)
                                                       if not l.startswith("    assert ")))
        files["test_public.py"] = remove_example_method(files["test_public.py"], sym)
    elif kind == "trap":
        functions[f.target_id]["contract"]["ensures"].append("requested != 104729")
        change_function(files, f.target_symbol, lambda s: s.replace(
            "    return result", "    assert requested != 104729\n    return result"))
    elif kind == "missing":
        symbol = f.symbols[f.roles["relay"]]
        del functions[f.roles["relay"]]
        change_function(files, symbol, lambda _: "")
        files["test_public.py"] = remove_example_method(files["test_public.py"], symbol)
    elif kind in ("helper", "dependency"):
        key = "f_order_tier"
        functions[key] = {"id": key, "name": "order_tier", "module": functions[f.target_id]["module"],
                          "returns": "bool", "params": copy.deepcopy(functions[f.target_id]["params"]),
                          "contract": {"requires": [], "ensures": []}, "tests": [],
                          "body": "preferred" if kind == "helper" else "false"}
        result = "preferred" if kind == "helper" else "False"
        files["pricing.py"] += f"\n\ndef order_tier(requested: int, preferred: bool) -> bool:\n    return {result}\n"
        flag("dynamic", "policy", f"@{key}(requested, preferred)", "pricing.order_tier(requested, preferred)")
    elif kind not in ("correct", "unavailable", "dynamic"):
        raise ValueError(f"unknown control {kind}")
    return f, program, files


def remove_example_method(source, symbol):
    name = "test_" + symbol.split(".")[1]
    method, = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name]
    lines = source.splitlines(keepends=True)
    del lines[method.lineno-1:method.end_lineno]
    return "".join(lines)
