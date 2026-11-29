"""Version 1 of the matched integer/bool corpus. All quantities are deterministic."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Task:
    prompt: str
    inspect: tuple
    affected: tuple


TASKS = {
    "initial": Task("Implement floor_zero(x: int) -> int in floor. Return max(x, 0) and declare that the result is nonnegative.", (), ("floor",)),
    "repair": Task("floor_zero returns 1 for a negative input. Repair it to return 0. Keep charge and the nonnegative postcondition working.", ("floor",), ("floor",)),
    "extend": Task("Add billable(x: int) -> bool in billable. Delegate to floor_zero and report whether the result is positive.", ("floor",), ("billable",)),
    "refactor": Task("Replace duplicated clipping logic in charge with a call to floor_zero, preserving behavior.", ("charge", "floor"), ("charge",)),
    "rename": Task("Rename floor_zero to nonnegative and preserve all callers and the existing interface of charge.", ("floor", "charge"), ("floor", "charge")),
    "interface": Task("Extend floor_zero(x: int, enabled: bool) to return zero when disabled. Update charge to call it with true, preserving charge(x).", ("floor", "charge"), ("floor", "charge")),
    "understand": Task("Which function does charge call directly, and what does charge(-3) return? Answer with an object containing callee (public name) and value.", ("charge", "floor"), ()),
    "local": Task("Change only charge so that input 7 is billed as 8. Preserve its current behavior on every other input.", ("charge", "floor"), ("charge",)),
    "contract": Task("Change floor_zero to return 1 for zero input. Preserve its independently declared nonnegative postcondition and behavior on positive and negative inputs.", ("floor",), ("floor",)),
}

# Each pair shares a mathematical interpretation within the corpus's i32 domain.
# Strings are actual source expressions accepted by the respective tools.
BODIES = {
    "floor": ("x if x >= 0 else 0", "if x >= 0 then x else 0"),
    "bug": ("x if x >= 0 else 1", "if x >= 0 then x else 1"),
    "charge": ("floor_zero(x)", "@floor(x)"),
    "billable": ("floor_zero(x) > 0", "@floor(x) > 0"),
    "renamed": ("nonnegative(x)", "@floor(x)"),
    "enabled": ("x if enabled and x >= 0 else 0", "if enabled then (if x >= 0 then x else 0) else 0"),
    "charge_enabled": ("floor_zero(x, True)", "@floor(x, true)"),
    "special": ("8 if x == 7 else floor_zero(x)", "if x == 7 then 8 else @floor(x)"),
    "one_at_zero": ("1 if x == 0 else (x if x > 0 else 0)", "if x == 0 then 1 else (if x > 0 then x else 0)"),
}


def function(key, name, body, returns="int", ensures=()):
    return {"id": key, "name": name, "module": "main", "params": [{"name": "x", "ty": "int"}],
            "returns": returns, "body": body, "contract": {"requires": [], "ensures": list(ensures)}, "tests": []}


def corpus(task, language, count, solved=False):
    """Generate baseline or reference state. Large fixtures add independent identities."""
    column = 0 if language == "python" else 1
    body = lambda key: BODIES[key][column]
    defs = {}
    if task != "initial" or solved:
        init_body = "bug" if task == "repair" and not solved else "floor"
        defs["floor"] = function("floor", "floor_zero", body(init_body), ensures=["result >= 0"])
    if task != "initial":
        defs["charge"] = function("charge", "charge", body("floor" if task == "refactor" and not solved else "charge"))
    if solved:
        if task == "extend":
            defs["billable"] = function("billable", "billable", body("billable"), returns="bool")
        elif task == "rename":
            defs["floor"]["name"] = "nonnegative"
            defs["charge"]["body"] = body("renamed")
        elif task == "interface":
            defs["floor"]["params"].append({"name": "enabled", "ty": "bool"})
            defs["floor"]["body"] = body("enabled")
            defs["charge"]["body"] = body("charge_enabled")
        elif task == "local":
            defs["charge"]["body"] = body("special")
        elif task == "contract":
            defs["floor"]["body"] = body("one_at_zero")
    for index in range(count):
        key = f"noise_{index:04d}"
        defs[key] = function(key, key, f"x if x > {index} else {index}" if column == 0 else f"if x > {index} then x else {index}")
    return defs


def cases(task):
    """An oracle independent of both source generators, tagged with expected scalar types."""
    vectors = []
    for x in (-2147483648, -27, -1, 0, 1, 6, 7, 8, 51, 2147483647):
        floor_value = 1 if task == "contract" and x == 0 else max(0, x)
        if task == "interface":
            vectors.extend([("floor", [x, True], floor_value), ("floor", [x, False], 0)])
        else:
            vectors.append(("floor", [x], floor_value))
        if task != "initial":
            vectors.append(("charge", [x], 8 if task == "local" and x == 7 else floor_value))
        if task == "extend":
            vectors.append(("billable", [x], x > 0))
    return vectors
