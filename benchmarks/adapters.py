"""Local tool adapters and isolated scratch projects for the four evaluation arms."""

import ast
import json
import re
import subprocess
import sys
from pathlib import Path


def wire(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def python_source(fn, names):
    """Render a normal importable module with one public annotated function."""
    tree = ast.parse(fn["body"], mode="eval")
    calls = {node.func.id for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    lines = [f"from {key} import {names[key]}" for key in sorted(names)
             if names[key] in calls and key != fn["id"]]
    if lines:
        lines.append("")
    params = ", ".join(f'{p["name"]}: {p["ty"]}' for p in fn["params"])
    lines.append(f'def {fn["name"]}({params}) -> {fn["returns"]}:')
    for condition in fn["contract"]["requires"]:
        lines.append("    assert " + condition)
    lines.append("    result = " + fn["body"])
    for condition in fn["contract"]["ensures"]:
        lines.append("    assert " + condition)
    lines.append("    return result")
    return "\n".join(lines) + "\n"


def parse_python(key, source):
    tree = ast.parse(source)
    (fn,) = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    body = None
    requires, ensures = [], []
    for stmt in fn.body:
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "result" for t in stmt.targets):
            body = ast.unparse(stmt.value)
        elif isinstance(stmt, ast.Assert):
            (requires if body is None else ensures).append(ast.unparse(stmt.test))
        elif body is None and isinstance(stmt, ast.Return):
            body = ast.unparse(stmt.value)
    return {"id": key, "name": fn.name, "module": "main",
            "params": [{"name": arg.arg, "ty": ast.unparse(arg.annotation)} for arg in fn.args.args],
            "returns": ast.unparse(fn.returns), "body": body,
            "contract": {"requires": requires, "ensures": ensures}, "tests": []}


class Native:
    def __init__(self, binary, root):
        self.command = [str(binary), "--store", str(root / "store"), "api"]

    def batch(self, requests):
        data = "".join(wire(req) + "\n" for req in requests)
        done = subprocess.run(self.command, input=data, text=True, capture_output=True, timeout=120)
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        if len(replies) != len(requests):
            raise ValueError(f"API returned {len(replies)} replies for {len(requests)} requests: {done.stderr.strip()}")
        for reply in replies:
            if not reply["ok"]:
                raise ValueError(wire(reply["error"]))
        if done.returncode:
            raise ValueError(done.stderr.strip() or f"API exited with status {done.returncode}")
        return [reply["result"] for reply in replies]

    def call(self, op, **fields):
        return self.batch([{"op": op, **fields}])[0]


class Arm:
    def __init__(self, arm, root, binary, baseline, scoped_signatures):
        self.python = arm.startswith("python-")
        self.textual = arm.endswith("-text")
        self.scoped_signatures = scoped_signatures
        self.files = root / "sources"
        self.files.mkdir()
        self.extension = ".py" if self.python else ".json"
        self.native = None if self.python else Native(binary, root)
        self.initial = baseline
        self.names = {key: fn["name"] for key, fn in baseline.items()}
        if self.native:
            self.native.call("init")
            tx = self.native.call("begin_transaction")["tx"]
            program = self.native.call("export_program", tx=tx)
            program["functions"] = baseline
            self.native.call("import_program", tx=tx, program=program)
            self.native.call("commit_transaction", tx=tx)
            self.tx = self.native.call("begin_transaction")["tx"]
            self.export = self.native.call("export_program", tx=self.tx)
        if self.python or self.textual:
            for key, fn in (baseline if self.python else self.export["functions"]).items():
                self.path(key).write_text(self.render(fn), encoding="utf-8")
        self.before = self.snapshot()  # Store exact initial values for collateral-change checks.

    def path(self, key):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", key):
            raise ValueError("invalid fixture key")
        return self.files / (key + self.extension)

    def render(self, fn):
        if self.python:
            return python_source(fn, self.names)
        return json.dumps(fn, ensure_ascii=False, sort_keys=True, indent=2) + "\n"

    def snapshot(self):
        if self.python or self.textual:
            return {p.stem: p.read_text(encoding="utf-8") for p in sorted(self.files.glob("*" + self.extension))}
        return self.native.call("export_program", tx=self.tx)["functions"]

    def python_function(self, key):
        path = self.path(key)
        if not path.is_file():
            raise ValueError("unknown function: " + key)
        return parse_python(key, path.read_text(encoding="utf-8"))

    def write_function(self, fn):
        self.names[fn["id"]] = fn["name"]
        self.path(fn["id"]).write_text(self.render(fn), encoding="utf-8")

    def perform(self, cmd):
        op = cmd["op"]
        if op == "run":
            key, args = cmd["id"], cmd["args"]
            if self.python:
                return self.execute([(key, args, None)], {key: self.python_function(key)})[0]
            if self.textual:
                self.import_sources()
            return self.native.call(op, tx=self.tx, id=key, args=args)
        if self.textual:
            if op == "list":
                return sorted(path.name for path in self.files.glob("*" + self.extension))
            filename = cmd["file"]
            if not filename.endswith(self.extension):
                raise ValueError(f"expected a {self.extension} file")
            path = self.path(filename[:-len(self.extension)])
            if op == "read":
                return path.read_text(encoding="utf-8")
            if op == "write":
                path.write_text(cmd["source"], encoding="utf-8")
                return True
        elif not self.python:
            permitted = {"inspect_symbol", "replace_implementation", "create_function", "rename_symbol",
                         "export_program", "import_program", "get_signature", "get_contract",
                         "get_dependencies", "get_dependents", "get_impact", "search_symbols"}
            if self.scoped_signatures:
                permitted.add("update_signature")
            if op in permitted:
                return self.native.call(**{**cmd, "tx": self.tx})
        else:
            if op == "inspect_symbol":
                return self.python_function(cmd["id"])
            if op == "create_function":
                fn = cmd["function"]
                if self.path(fn["id"]).exists():
                    raise ValueError("function already exists")
                self.write_function(fn)
                return True
            if op in {"replace_implementation", "update_signature"}:
                fn = self.python_function(cmd["id"])
                if op == "update_signature":
                    fn["params"] = cmd["params"]
                fn["body"] = cmd["body"]
                self.write_function(fn)
                return True
            if op == "rename_symbol":
                key, name = cmd["id"], cmd["name"]
                if not name.isidentifier() or name in self.names.values():
                    raise ValueError("invalid or occupied symbol name")
                old = self.names[key]
                definitions = {k: self.python_function(k) for k in self.names}
                definitions[key]["name"] = name
                self.names[key] = name
                for fn in definitions.values():
                    tree = ast.parse(fn["body"], mode="eval")
                    changed = False
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == old:
                            node.func.id = name
                            changed = True
                    if changed:
                        fn["body"] = ast.unparse(tree)
                    if changed or fn["id"] == key:
                        self.write_function(fn)
                return True
        raise ValueError("unsupported operation: " + op)

    def import_sources(self):
        self.export["functions"] = {k: json.loads(src) for k, src in self.snapshot().items()}
        self.native.call("import_program", tx=self.tx, program=self.export)

    def finalize(self):
        if not self.native:
            return {k: parse_python(k, src) for k, src in self.snapshot().items()}
        if self.textual:
            self.import_sources()
        self.native.call("commit_transaction", tx=self.tx)
        committed = self.native.call("export_program")
        if committed["modules"] != self.export["modules"]:
            raise ValueError("task changed the module graph")
        return committed["functions"]

    def execute(self, vectors, definitions):
        if self.native:
            return self.native.batch([{"op": "run", "id": key, "args": args} for key, args, _ in vectors])
        queries = [(key, definitions[key]["name"], args) for key, args, _ in vectors]
        # Independent interpreter avoids stale module caches between trials.
        script = ("import importlib, json, sys\n"
                  "sys.path.insert(0, sys.argv[1])\n"
                  "print(json.dumps([getattr(importlib.import_module(k), n)(*args) "
                  "for k, n, args in json.load(sys.stdin)]))")
        done = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(self.files)],
                              input=wire(queries), text=True, capture_output=True, timeout=15)
        if done.returncode:
            raise ValueError(done.stderr.strip()[-1000:])
        return json.loads(done.stdout)
