"""Seeded multi-module discount fixture and its editing/validation tools."""

import ast
import hashlib
import json
import operator
import random
import re

from adapters import Native
from fixtures import function


def opaque(seed, role, prefix="f"):
    return prefix + hashlib.sha256(f"{seed}:{role}".encode()).hexdigest()[:10]


class Fixture:
    def __init__(self, seed, noise, fanout, python):
        self.seed = seed
        self.python = python
        self.functions = {}
        self.paths = {}
        self.modules = {}
        self.callees = {}
        self.channels = {"wholesale": [], "checkout": [], "refund": []}
        self.policies = {}

        def add(role, name, module, expr, callee=None):
            key = opaque(seed, role)
            module_id = opaque(seed, module, "m")
            self.modules[module_id] = {"id": module_id, "name": module}
            fn = function(key, name, expr, ensures=["result >= 0", "result <= 100"])
            fn.update(module=module_id, params=[{"name": "requested", "ty": "int"}])
            self.functions[key] = fn
            self.paths[key] = f"{module}/{name}." + ("py" if python else "json")
            self.callees[key] = callee
            return key

        tags = ["harbor", "meadow", "ridge"]
        random.Random(seed).shuffle(tags)
        for channel, tag in zip(self.channels, tags):
            name = f"discount_limit_{tag}"
            expr = ("min(80, max(0, requested))" if python else
                    "let cap = 80 in if requested < 0 then 0 else if requested > cap then cap else requested")
            self.policies[channel] = add("policy-" + tag, name, "pricing", expr)

        def caller(role, name, module, channel):
            key = self.policies[channel]
            callee = self.functions[key]["name"] if python else "@" + key
            self.channels[channel].append(add(role, name, module, callee + "(requested)", key))

        caller("entry-w", "wholesale_quote", "wholesale", "wholesale")
        caller("entry-c", "checkout_quote", "checkout", "checkout")
        caller("entry-r", "refund_quote", "refunds", "refund")
        for i in range(1, fanout):
            # Partner integrations reach the same rule across module boundaries.
            caller(f"partner-{i}", f"partner_allowance_{i:03d}", "partners", "wholesale")
        for i in range(noise):
            # Occasional matching terms make broad searches more expensive.
            name = ("quote_audit" if i % 4 == 0 else "ledger_bucket") + f"_{i:03d}"
            cap = i % 57 + 1
            body = (f"min({cap}, max(0, requested))" if python else
                    f"if requested < 0 then 0 else if requested > {cap} then {cap} else requested")
            add(f"archive-{i}", name, "reporting", body)

    def python_source(self, key):
        fn = self.functions[key]
        ref = self.callees[key]
        head = ""
        if ref:
            imported = self.paths[ref][:-3].replace("/", ".")
            head = f"from {imported} import {self.functions[ref]['name']}\n\n"
        return (head + f"def {fn['name']}(requested: int) -> int:\n"
                + f"    result = {fn['body']}\n"
                + "    assert result >= 0\n    assert result <= 100\n    return result\n")


CMP = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
       ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne}


def expression(src, imported_name=None, detailed=False):
    tree = ast.parse(src, mode="eval").body
    nodes = list(ast.walk(tree))
    if len(nodes) > 128:
        raise ValueError("expression exceeds discovery subset limit")
    arities = {"min": 2, "max": 2}
    if imported_name:
        arities[imported_name] = 1
    for node in nodes:
        if isinstance(node, ast.Constant) and type(node.value) is int and -(2 ** 31) <= node.value < 2 ** 31:
            continue
        if isinstance(node, ast.Name) and (node.id == "requested" or node.id in arities):
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            if arities.get(node.func.id) == len(node.args):
                continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP:
            continue
        if isinstance(node, (ast.IfExp, ast.Load)) or type(node) in CMP:
            continue
        if detailed:
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in arities:
                raise ValueError(f"{node.func.id} expects {arities[node.func.id]} positional arguments")
            if isinstance(node, ast.Name):
                raise ValueError(f"unknown expression name {node.id!r}; use the input parameter or a declared function")
            raise ValueError(f"unsupported {type(node).__name__}; use integer literals, the input parameter, "
                             "comparisons, conditionals, min/max or the declared imported function")
        raise ValueError("unsupported Python expression in discovery fixture")
    return tree


def scalar(node, requested, calls):
    """Interpret only the fixture's closed integer expression subset, without eval/import/exec."""
    if isinstance(node, ast.Constant) and type(node.value) is int and -(2 ** 31) <= node.value < 2 ** 31:
        return node.value
    if isinstance(node, ast.Name) and node.id == "requested":
        return requested
    if isinstance(node, ast.IfExp):
        return scalar(node.body if scalar(node.test, requested, calls) else node.orelse, requested, calls)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP:
        return CMP[type(node.ops[0])](scalar(node.left, requested, calls), scalar(node.comparators[0], requested, calls))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        values = [scalar(a, requested, calls) for a in node.args]
        if node.func.id in ("min", "max") and len(values) == 2:
            return (min if node.func.id == "min" else max)(values)
        if node.func.id in calls and len(values) == 1:
            return calls[node.func.id](values[0])
    raise ValueError("unsupported Python expression in discovery fixture")


class Project:
    def __init__(self, arm, root, binary, fixture, validation_feedback=False):
        self.fixture = fixture
        self.python = fixture.python
        self.text = arm.endswith("-text")
        self.validation_feedback = validation_feedback
        self.files = root / "sources"
        self.files.mkdir()
        self.by_path = {path: key for key, path in fixture.paths.items()}
        self.native = None if self.python else Native(binary, root)
        if self.native:
            self.native.call("init")
            tx = self.native.call("begin_transaction")["tx"]
            self.native.call("import_program", tx=tx, program={"modules": fixture.modules, "functions": fixture.functions})
            self.native.call("commit_transaction", tx=tx)
            self.baseline = self.native.call("export_program")["functions"]
            self.tx = self.native.call("begin_transaction")["tx"]
        else:
            self.baseline = fixture.functions
        if self.text or self.python:
            for path, key in self.by_path.items():
                content = (fixture.python_source(key) if self.python else
                           json.dumps(self.baseline[key], indent=2, sort_keys=True) + "\n")
                destination = self.files / path
                destination.parent.mkdir(exist_ok=True)
                destination.write_text(content, encoding="utf-8")

    def source(self, path):
        if path not in self.by_path:
            raise ValueError("unknown source file")
        return (self.files / path).read_text(encoding="utf-8")

    def parsed_python(self, key):
        """Keep imports, signature and contracts exactly as authored; allow an expression edit."""
        source = self.source(self.fixture.paths[key])
        current = ast.parse(source)
        base = ast.parse(self.fixture.python_source(key))
        try:
            stmt = current.body[-1].body[0]
            body = ast.unparse(stmt.value)
            stmt.value = base.body[-1].body[0].value
        except (AttributeError, IndexError):
            raise ValueError("expected a function assigning its expression to result") from None
        if ast.dump(current) != ast.dump(base):
            raise ValueError("source changed outside its allowed implementation expression")
        return dict(self.baseline[key], body=body)

    def python_callers(self, key):
        """Resolve imports and calls in the working sources, including draft edits."""
        module = self.fixture.paths[key][:-3].replace("/", ".")
        name = self.baseline[key]["name"]
        callers = []
        for path, caller in self.by_path.items():
            tree = ast.parse(self.source(path))
            bindings = {alias.asname or alias.name for node in tree.body
                        if isinstance(node, ast.ImportFrom) and node.module == module
                        for alias in node.names if alias.name == name}
            if any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in bindings
                   for n in ast.walk(tree)):
                callers.append(caller)
        return sorted(callers)

    def apply(self, action):
        op = action["op"]
        if op == "validate" and self.validation_feedback:
            if set(action) != {"op"}:
                raise ValueError("validate takes no arguments")
            return self.validate()
        if self.text:
            if op == "search":
                query = action["query"]
                return [{"file": path, "line": n, "text": line.strip()}
                        for path in sorted(self.by_path)
                        for n, line in enumerate(self.source(path).splitlines(), 1) if query in line]
            path = action["file"]
            src = self.source(path)
            if op == "read":
                return src
            if op == "edit":
                old, new = action["old"], action["new"]
                if not isinstance(old, str) or not old or src.count(old) != 1:
                    raise ValueError("old must match one unique source substring")
                (self.files / path).write_text(src.replace(old, new), encoding="utf-8")
                return True
        elif op in {"search_symbols", "inspect_symbol", "get_callers", "replace_implementation"}:
            if self.native:
                return self.native.call(**action, tx=self.tx)
            if op == "search_symbols":
                query = action["query"]
                hits = [dict(m, kind="module") for m in self.fixture.modules.values()
                        if query in m["name"] or query in m["id"]]
                hits.extend({"id": key, "name": fn["name"], "module": fn["module"], "kind": "function"}
                            for key, fn in self.baseline.items() if query in fn["name"] or query in key)
                return sorted(hits, key=lambda x: x["id"])
            key = action["id"]
            if key not in self.baseline:
                raise ValueError("unknown function")
            if op == "inspect_symbol":
                return self.parsed_python(key)
            if op == "get_callers":
                return self.python_callers(key)
            if op == "replace_implementation":
                path = self.fixture.paths[key]
                tree = ast.parse(self.source(path))
                ref = self.fixture.callees[key]
                name = self.baseline[ref]["name"] if ref else None
                tree.body[-1].body[0].value = expression(action["body"], name)
                (self.files / path).write_text(ast.unparse(tree) + "\n", encoding="utf-8")
                return True
        raise ValueError("unsupported operation")

    def validate(self):
        if self.python:
            diagnostics = []
            for key, path in self.fixture.paths.items():
                handle = path if self.text else key
                try:
                    fn = self.parsed_python(key)
                except SyntaxError as exc:
                    diagnostics.append({"code": "PY_SYNTAX", "entity": handle,
                                        "location": f"line {exc.lineno}, column {exc.offset}", "message": exc.msg})
                    continue
                except ValueError as exc:
                    diagnostics.append({"code": "PY_STRUCTURE", "entity": handle, "message": str(exc),
                                        "suggestion": "Keep the imports, annotated signature, assertions and return. "
                                                      "Edit only the expression assigned to result."})
                    continue
                ref = self.fixture.callees[key]
                name = self.baseline[ref]["name"] if ref else None
                try:
                    tree = expression(fn["body"], name, detailed=True)
                    actual = python_type(tree)
                    if actual != fn["returns"]:
                        diagnostics.append({"code": "PY_TYPE", "entity": handle, "location": "body",
                                            "expected": fn["returns"], "actual": actual,
                                            "message": "the result expression must match the annotated return type"})
                except ValueError as exc:
                    diagnostics.append({"code": "PY_EXPRESSION", "entity": handle, "location": "body",
                                        "message": str(exc)})
            return {"valid": not diagnostics, "diagnostics": diagnostics}
        if self.text:
            definitions = {}
            diagnostics = []
            for path, key in self.by_path.items():
                try:
                    definitions[key] = json.loads(self.source(path))
                except json.JSONDecodeError as exc:
                    diagnostics.append({"code": "JSON_SYNTAX", "entity": path,
                                        "location": f"line {exc.lineno}, column {exc.colno}", "message": exc.msg})
            if diagnostics:
                return {"valid": False, "diagnostics": diagnostics}
            # Text files are the working draft. Stage a preview without changing the driver's transaction.
            preview = self.native.call("begin_transaction")["tx"]
            try:
                program = {"modules": self.fixture.modules, "functions": definitions}
                try:
                    self.native.call("import_program", tx=preview, program=program)
                except ValueError as exc:
                    # Deserialize each record with the same Rust schema to locate a malformed source file.
                    if json.loads(str(exc)).get("code") != "INVALID_REQUEST":
                        raise
                    for path, key in self.by_path.items():
                        single = {"modules": self.fixture.modules, "functions": {key: definitions[key]}}
                        try:
                            self.native.call("import_program", tx=preview, program=single)
                        except ValueError as record_exc:
                            error = json.loads(str(record_exc))
                            if error.get("code") != "INVALID_REQUEST":
                                raise
                            diagnostics.append({"code": "INVALID_RECORD", "entity": path, "message": error["message"]})
                    if not diagnostics:
                        raise
                    return {"valid": False, "diagnostics": diagnostics}
                report = self.native.call("validate", tx=preview)
            finally:
                self.native.call("rollback_transaction", tx=preview)
        else:
            report = self.native.call("validate", tx=self.tx)
        # Keep the compiler's relevant errors. A valid response need not disclose a project inventory.
        fields = ("code", "entity", "location", "message", "expected", "actual", "suggestion")
        diagnostics = [{k: item[k] for k in fields if k in item} for item in report["diagnostics"]]
        if self.text:
            for item in diagnostics:
                if item.get("entity") in self.fixture.paths:
                    item["entity"] = self.fixture.paths[item["entity"]]
        return {"valid": report["valid"], "diagnostics": diagnostics}

    def candidate(self):
        if self.python:
            return {key: self.parsed_python(key) for key in self.baseline}
        if self.text:
            fns = {key: json.loads(self.source(path)) for path, key in self.by_path.items()}
            self.native.call("import_program", tx=self.tx, program={"modules": self.fixture.modules, "functions": fns})
        self.native.call("commit_transaction", tx=self.tx)
        return self.native.call("export_program")["functions"]

    def run_cases(self, fns, vectors):
        if self.native:
            return self.native.batch([{"op": "run", "id": key, "args": [x]} for _, key, x, _ in vectors])
        expressions = {}
        for key, fn in fns.items():
            ref = self.fixture.callees[key]
            expressions[key] = expression(fn["body"], fns[ref]["name"] if ref else None)

        def invoke(key, value):
            ref = self.fixture.callees[key]
            bindings = {fns[ref]["name"]: lambda x: invoke(ref, x)} if ref else {}
            result = scalar(expressions[key], value, bindings)
            if type(result) is not int or not 0 <= result <= 100:
                raise ValueError("Python result breaks the public type or postcondition")
            return result

        return [invoke(key, x) for _, key, x, _ in vectors]


def python_type(node):
    """Check scalar use after the expression has passed the discovery AST allowlist."""
    if isinstance(node, ast.Constant) or isinstance(node, ast.Name) and node.id == "requested":
        return "int"
    if isinstance(node, ast.Compare):
        python_type(node.left)
        python_type(node.comparators[0])
        return "bool"
    if isinstance(node, ast.IfExp):
        python_type(node.test)  # Python permits a scalar truth value as the condition.
        left, right = python_type(node.body), python_type(node.orelse)
        if left != right:
            raise ValueError("the two conditional branches must return the same scalar type")
        return left
    if isinstance(node, ast.Call):
        if any(python_type(arg) != "int" for arg in node.args):
            raise ValueError(f"{node.func.id} expects integer arguments")
        return "int"
    raise ValueError("expected a scalar value; call imported functions, min or max with arguments")


def grade(project, report):
    fixture = project.fixture
    fns = project.candidate()
    key = fixture.policies["wholesale"]
    changed = sorted(k for k in fns.keys() | project.baseline.keys() if fns.get(k) != project.baseline.get(k))
    expected_handles = {fixture.paths[k] if project.text else k for k in fixture.channels["wholesale"]}
    checks = {"target_changed": key in changed, "collateral_unchanged": set(changed) <= {key},
              "target_interface_preserved": {k: v for k, v in fns[key].items() if k != "body"} ==
                                            {k: v for k, v in project.baseline[key].items() if k != "body"},
              "direct_callers_reported": isinstance(report, list) and all(isinstance(h, str) for h in report)
                                        and len(report) == len(expected_handles) and set(report) == expected_handles}
    rng = random.Random(fixture.seed ^ 0x4B87)
    points = [-2147483648, -1, 0, 1, 79, 80, 81, 89, 90, 91, 100, 2147483647]
    points += rng.sample(range(-40, 145), 5)
    vectors = [(channel, caller, x, min(cap, max(0, x)))
               for channel, keys in fixture.channels.items()
               for cap in [90 if channel == "wholesale" else 80] for caller in keys for x in points]
    values = project.run_cases(fns, vectors)
    if len(values) != len(vectors):
        raise ValueError("incomplete grading output")
    for channel in fixture.channels:
        checks[channel + "_behavior"] = all(type(y) is int and y == expected
                                            for (c, _, _, expected), y in zip(vectors, values) if c == channel)
    return {"success": all(checks.values()), "checks": checks, "changed_entity_count": len(changed),
            "passed_values": sum(type(y) is int and y == e for (_, _, _, e), y in zip(vectors, values)),
            "total_values": len(vectors)}
