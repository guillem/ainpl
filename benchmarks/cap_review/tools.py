"""Metered cap-review participant gateway. setup() and finalize() are operator APIs."""
import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from lsp_compare import WorkspaceTools

CALLS = 28
SECONDS = 600

COMMON = """Run one action with ../tool '{"op":"OP","field":"value"}' from project/.
You can also pipe one JSON object to ../tool on stdin. Replies have ok and result or error.
Use only this gateway for project access. Each operation counts once, including help and errors.
You have 28 operations plus one terminal submission, within 10 minutes of the first gateway call.
finish takes affected (list of direct caller handles) and optional summary (text).
Example: ../tool '{"op":"finish","affected":[],"summary":"..."}'
"""
AINPL = """A native draft is already open. Queries, runs and edits use the current draft.
Available queries:
  list_modules, list_types, head
  search_symbols(query?,module?), find_symbols(query,module?,limit?)
  inspect_symbol(id), get_signature(id), get_contract(id), get_implementation(id)
  get_context(id), get_dependencies(id), get_type_dependencies(id), get_dependents(id)
  get_callers(id) for direct callers; get_impact(id) for transitive impact
  project(id?) for editable declaration text, export_program() for the logical snapshot
  diff_revisions(from?,to?) defaults to the initial revision versus the current draft
  validate(full?) for static diagnostics, contract and test totals; full:true gives all evidence
  tests(full?) for stored examples and diagnostics; verify(id) for one contract; run(id,args)
  compile() checks Wasm generation and returns byte count and SHA-256
Draft edits:
  replace_implementation(id,body), replace_projection(id,text), update_contract(id,contract)
  add_test(id,test:{name,args,expected}), update_signature(id,params,returns)
  create_function(function), create_module(module), create_type(declaration), update_type_cases(id,cases)
  rename_symbol(id,name), move_symbol(id,module), import_program(program), apply_edits(edits)
Draft control:
  commit_transaction, begin_transaction, rollback_transaction. Changes require an open draft.
  finish validates and commits an open draft, then pins the committed revision.
Use stable function IDs in affected. Expressions use if condition then expr else expr, let x = expr in expr,
and @id(args). A function contract contains requires and ensures expression lists. In ensures, result is the return value.
Examples: {"op":"list_modules"}  {"op":"find_symbols","query":"invoice"}  {"op":"validate"}
"""
PYTHON = """This is an ordinary Python project. File handles are relative paths. Symbol handles for affected are module.function.
  list() lists authored project files
  read(file,start?,end?) reads UTF-8 text, optionally an inclusive one-based line range
  search_text(query) returns case-sensitive line matches (file,line,text)
  search_symbols(query) looks up functions using Pyright's workspace symbol request
  callers(location), callees(location) use actual Pyright incoming/outgoing call hierarchy.
    Supply the location from search_symbols or another hierarchy result, including file,line,character.
    Pyright positions are zero-based and results include the fully qualified symbol.
  edit(file,old,new) replaces one unique source substring
  write(file,source) writes a complete .py file, including new files
  diagnostics() runs the Pyright CLI; tests() runs the public unittest suite
  run(symbol,args) evaluates one project function with JSON arguments
  finish(affected,summary?) pins the exact submitted files
Examples: {"op":"list"}  {"op":"search_symbols","query":"invoice"}  {"op":"diagnostics"}
"""

READ = set("""list_modules list_types search_symbols find_symbols inspect_symbol get_signature get_contract
get_implementation get_context get_dependencies get_type_dependencies get_dependents get_callers
get_impact project export_program validate verify run diff_revisions compile""".split())
EDIT = set("""replace_implementation replace_projection update_contract add_test update_signature create_function
create_module create_type update_type_cases rename_symbol move_symbol import_program apply_edits""".split())


class ToolError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.error = {"code": code, "message": message, **details}


def write_json(path, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")
    os.replace(f.name, path)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def finite_number(token):
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("a JSON number must be finite")
    return value


def stamp():
    return {"utc": datetime.now(timezone.utc).isoformat(), "monotonic_ns": time.monotonic_ns()}


def log(private, record):
    with (private / "events.jsonl").open("a", encoding="utf-8") as f:
        print(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")), file=f, flush=True)


@contextmanager
def locked(private):
    # Participant launches are serializable even when a client issues two tools concurrently.
    import fcntl
    with (private / "gateway.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def native(config, op, **fields):
    command = [config["binary"], "--store", config["store"], "api"]
    r = subprocess.run(command, input=json.dumps({"op": op, **fields}) + "\n", capture_output=True,
                       text=True, timeout=60, check=True)
    envelope = json.loads(r.stdout)
    if not envelope["ok"]:
        error = envelope["error"]
        raise ToolError(**error)
    return envelope["result"]


def project_path(root, rel):
    if not isinstance(rel, str):
        raise ValueError("file must be a relative path")
    path = Path(rel)
    if not path.parts or path.is_absolute() or any(part == ".." or part.startswith(".") for part in path.parts):
        raise ValueError("use a relative project path")
    result = root / path
    if result.resolve() != result or "__pycache__" in path.parts:
        raise ValueError("file must be an authored project path")
    return result


def authored(root):
    return {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
            and not any(s.startswith(".") for s in p.relative_to(root).parts)}


def executable(command):
    target = shutil.which(str(command)) if command else None
    if target is None:
        raise ValueError(f"missing executable: {command}")
    return str(Path(target).resolve())


def setup(workspace, arm, *, binary=None, program=None, files=None, server=None, pyright=None, tests=None):
    """Build a fresh standalone trial directory without starting its participant clock."""
    from cap_review.fixture import program_hash, python_tree_hash, write_tree
    root = Path(workspace).resolve()
    if arm not in ("ainpl", "python") or root == ROOT or ROOT in root.parents:
        raise ValueError("set up a fresh external workspace for arm ainpl or python")
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError("trial workspace must be empty")
    project, private = root / "project", root / "private"
    project.mkdir()
    private.mkdir(mode=0o700)
    baseline = private / "baseline"
    baseline.mkdir()
    config = {"arm": arm, "tests": tests if tests is not None else ["test_public.py"]}
    state = {"calls": 0, "start": None, "finished": False, "tx": None}
    if arm == "ainpl":
        config.update(binary=executable(binary), store=str(project / "store"))
        native(config, "init")
        tx = native(config, "begin_transaction")["tx"]
        native(config, "import_program", tx=tx, program=program)
        config["initial_revision"] = native(config, "commit_transaction", tx=tx)["revision"]
        base_program = native(config, "export_program", revision=config["initial_revision"])
        config["initial_identity"] = program_hash(base_program)
        write_json(baseline / "program.json", base_program)
        state["tx"] = native(config, "begin_transaction")["tx"]
    else:
        config.update(server=executable(server or "pyright-langserver"), pyright=executable(pyright or "pyright"))
        for name, source in files.items():
            path = project_path(project, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.encode() if isinstance(source, str) else source)
        config["initial_identity"] = python_tree_hash(files)
        write_tree(baseline / "sources", files)
    write_json(private / "config.json", config)
    write_json(private / "state.json", state)
    (private / "events.jsonl").touch()
    (root / "TOOLS.md").write_text(COMMON + "\n" + (AINPL if arm == "ainpl" else PYTHON), encoding="utf-8")
    launcher = root / "tool"
    cmd = shlex.join([sys.executable, "-B", str(HERE / "tools.py"), "--workspace", str(root)])
    launcher.write_text('#!/bin/sh\nexec ' + cmd + ' "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


def native_action(config, state, op, action):
    if "tx" in action or "revision" in action:
        raise ValueError("the gateway selects the current trial draft or HEAD automatically")
    if op == "head":
        return native(config, op)
    if op == "begin_transaction":
        if state["tx"]:
            raise ValueError("a draft is already open")
        result = native(config, op)
        state["tx"] = result["tx"]
        return result
    if op in {"commit_transaction", "rollback_transaction"}:
        if not state["tx"]:
            raise ValueError("no open draft")
        result = native(config, op, tx=state["tx"])
        state["tx"] = None
        return result
    if op not in READ | EDIT | {"tests"}:
        raise ValueError("unknown native action")
    if op in EDIT and state["tx"] is None:
        raise ValueError("begin_transaction to open an editable draft")
    fields = dict(action)
    full = fields.pop("full", False) if op in {"tests", "validate"} else False
    if op == "diff_revisions":
        fields.setdefault("from", config["initial_revision"])
    if state["tx"] and "to" not in fields:
        fields["tx"] = state["tx"]
    result = native(config, "validate" if op == "tests" else op, **fields)
    if op == "compile":
        wasm = bytes(result)
        return {"bytes": len(wasm), "sha256": hashlib.sha256(wasm).hexdigest()}
    if op == "tests":
        examples = result["tests"]
        return {"static": result["static"], "passed": sum(t["passed"] for t in examples), "total": len(examples),
                "tests": examples if full else [t for t in examples if not t["passed"]],
                "diagnostics": result["diagnostics"]}
    if op == "validate" and not full:
        examples = result["tests"]
        return {"valid": result["valid"], "static": result["static"], "diagnostics": result["diagnostics"],
                "tests_passed": sum(t["passed"] for t in examples), "tests_total": len(examples),
                "contract_status": {k: v["status"] for k, v in result["verification"].items()}}
    return result


class PythonProject:
    """Project access expected by the existing live Pyright adapter."""
    def __init__(self, path):
        self.files = path
        self.by_path = {p: path / p for p in authored(path) if p.endswith(".py")}

    def source(self, file):
        return project_path(self.files, file).read_bytes().decode()


def pyright_lookup(project, server, op, fields):
    adapter = WorkspaceTools(project, server)
    started = False
    try:
        adapter.client.start(project.by_path)
        started = True
        matches = adapter.apply({"op": op, **fields})
        scopes = {}
        for hit in matches:
            file = hit["file"]
            if file not in scopes:
                try:
                    tree = ast.parse(project.source(file))
                except SyntaxError:
                    scopes[file] = []
                else:
                    scopes[file] = sorted((n.lineno, n.end_lineno, n.name) for n in ast.walk(tree)
                                          if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)))
            line = hit["line"] + 1
            enclosing = [name for start, end, name in scopes[file] if start < line <= end]
            hit["symbol"] = ".".join([*Path(file).with_suffix("").parts, *enclosing, hit["name"]])
        return matches
    finally:
        adapter.client.close(orderly=started)


def python_action(root, config, op, fields):
    if op == "list":
        return list(authored(root))
    if op == "read":
        src = project_path(root, fields["file"]).read_bytes().decode()
        if "start" in fields or "end" in fields:
            lines = src.splitlines(keepends=True)
            start, end = fields.get("start", 1), fields.get("end", len(lines))
            if type(start) is not int or type(end) is not int or start < 1 or end < start:
                raise ValueError("expected inclusive one-based start and end")
            return "".join(lines[start-1:end])
        return src
    if op == "search_text":
        query = fields["query"]
        return [{"file": file, "line": i, "text": line} for file, path in authored(root).items()
                for i, line in enumerate(path.read_bytes().decode().splitlines(), 1) if query in line]
    if op in {"callers", "callees", "search_symbols"}:
        return pyright_lookup(PythonProject(root), config["server"], op, fields)
    if op in {"edit", "write"}:
        path = project_path(root, fields["file"])
        if path.suffix != ".py":
            raise ValueError("choose a .py source file")
        if op == "edit":
            src = path.read_bytes().decode()
            old, new = fields["old"], fields["new"]
            if not old or src.count(old) != 1:
                raise ValueError("old text must occur exactly once")
            src = src.replace(old, new, 1)
        else:
            src = fields["source"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(src.encode())
        return {"updated": True}
    if op == "diagnostics":
        proc = subprocess.run([config["pyright"], "--outputjson"], cwd=root, capture_output=True, text=True, timeout=55)
        if proc.returncode not in (0, 1):
            raise ValueError(proc.stdout or proc.stderr)
        report = json.loads(proc.stdout)
        ds = []
        for d in report["generalDiagnostics"]:
            pos = d["range"]["start"]
            ds.append({"file": Path(d["file"]).relative_to(root).as_posix(), **pos,
                       "severity": d["severity"], "message": d["message"]})
        return {"valid": report["summary"]["errorCount"] == 0, "diagnostics": ds}
    if op == "tests":
        proc = subprocess.run([sys.executable, "-E", "-B", "-m", "unittest", *config["tests"]],
                              cwd=root, capture_output=True, text=True, timeout=40)
        return {"passed": proc.returncode == 0, "output": (proc.stdout + proc.stderr).strip()}
    if op == "run":
        module, function = fields["symbol"].rsplit(".", 1)
        components = module.split(".") + [function]
        if not all(x.isidentifier() for x in components) or not (root.joinpath(*components[:-1]).with_suffix(".py")).is_file():
            raise ValueError("use an authored module.function handle")
        script = ("import importlib,json,sys\n"
                  "sys.path.insert(0,sys.argv[1])\n"
                  "m,f,args=json.load(sys.stdin)\n"
                  "print(json.dumps(getattr(importlib.import_module(m),f)(*args), allow_nan=False))")
        proc = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(root)], cwd=root,
                              input=json.dumps([module, function, fields["args"]]), capture_output=True, text=True, timeout=15)
        if proc.returncode:
            raise ValueError(proc.stderr.strip())
        return json.loads(proc.stdout)
    raise ValueError("unknown Python action")


def snapshot(root, config, state, reason, submission=None, rejection=None):
    """Capture the exact candidate independent of session status. Keep any open draft separate."""
    from cap_review.fixture import program_hash, python_tree_hash, read_tree, write_tree
    private = root / "private"
    dest = private / "candidate"
    if dest.exists():
        return load(dest / "manifest.json")
    with tempfile.TemporaryDirectory(dir=private) as temporary:
        staged = Path(temporary) / "candidate"
        staged.mkdir()
        accepted = submission is not None and rejection is None
        manifest = {"arm": config["arm"], "reason": reason, "submitted": accepted,
                    "submission": submission, "affected": (submission or {}).get("affected", []),
                    "rejection": rejection, **stamp()}
        if config["arm"] == "ainpl":
            revision = native(config, "head")["revision"]
            program = native(config, "export_program", revision=revision)
            write_json(staged / "program.json", program)
            manifest.update(candidate_id=revision, revision=revision, identity=program_hash(program),
                            base=config["initial_revision"], store=config["store"])
            if state["tx"]:
                draft = native(config, "export_program", tx=state["tx"])
                write_json(staged / "open-draft.json", draft)
                manifest["open_draft"] = {"tx": state["tx"], "identity": program_hash(draft)}
        else:
            files = read_tree(root / "project")
            identity = python_tree_hash(files)
            write_tree(staged / "sources", files)
            manifest.update(candidate_id=identity, identity=identity, base=config["initial_identity"])
        if config.get("report_transitive"):
            manifest["transitive"] = (submission or {}).get("transitive", [])
            if "open_draft" in manifest:
                manifest["pinned_artifact"] = "open-draft.json"
                manifest["pinned_identity"] = manifest["open_draft"]["identity"]
            else:
                manifest["pinned_artifact"] = "program.json" if config["arm"] == "ainpl" else "sources"
                manifest["pinned_identity"] = manifest["identity"]
        write_json(staged / "manifest.json", manifest)
        staged.rename(dest)
    return manifest


def pin_reply(manifest):
    return {k: manifest[k] for k in ("submitted", "candidate_id", "identity", "revision", "reason",
                                     "pinned_artifact", "pinned_identity") if k in manifest}


def finish(root, config, state, action):
    try:
        affected = action.get("affected")
        if not isinstance(affected, list) or any(not isinstance(a, str) for a in affected):
            raise ToolError("INVALID_SUBMISSION", "finish requires an affected array of direct caller handles")
        if config.get("report_transitive"):
            indirect = action.get("transitive")
            if not isinstance(indirect, list) or any(not isinstance(a, str) for a in indirect):
                raise ToolError("INVALID_SUBMISSION", "finish requires a transitive array of indirect dependent handles")
        if config["arm"] == "ainpl" and state["tx"]:
            native_action(config, state, "commit_transaction", {})
    except ToolError as error:
        manifest = snapshot(root, config, state, "rejected_submission", action, error.error)
        state["finished"] = True
        raise ToolError("SUBMISSION_REJECTED", str(error), cause=error.error, candidate=pin_reply(manifest)) from error
    manifest = snapshot(root, config, state, "finish", action)
    state["finished"] = True
    return pin_reply(manifest)


def finalize(workspace, reason="eof"):
    """Operator step for a participant exit, timeout or failed handoff. Safe to repeat."""
    root = Path(workspace).resolve()
    private = root / "private"
    with locked(private):
        state = load(private / "state.json")
        if (private / "candidate" / "manifest.json").is_file():
            return load(private / "candidate" / "manifest.json")
        manifest = snapshot(root, load(private / "config.json"), state, reason)
        state["finished"] = True
        write_json(private / "state.json", state)
        log(private, {"event": "finalize", **stamp(), "calls": state["calls"], "candidate": pin_reply(manifest)})
        return manifest


def dispatch(workspace, raw):
    root = Path(workspace).resolve()
    private = root / "private"
    with locked(private):
        config = load(private / "config.json")
        call_limit = config.get("call_limit", CALLS)
        state = load(private / "state.json")
        start = stamp()
        state["seq"] = state.get("seq", 0) + 1
        if state["start"] is None:
            state["start"] = start
        seq = state["seq"]
        elapsed = (start["monotonic_ns"] - state["start"]["monotonic_ns"]) / 1e9
        try:
            action = json.loads(raw, parse_float=finite_number, parse_constant=finite_number)
        except (ValueError, TypeError):
            action = None
        log(private, {"event": "request", "seq": seq, **start, "request": action,
                      **({"raw": raw} if action is None else {})})
        try:
            op = action.get("op") if isinstance(action, dict) else None
            if state["finished"] or (private / "candidate/manifest.json").exists():
                raise ToolError("TRIAL_CLOSED", "The candidate is already pinned")
            if elapsed >= SECONDS:
                raise ToolError("TIME_EXHAUSTED", "The 10-minute work budget expired")
            if op != "finish":
                if state["calls"] >= call_limit:
                    raise ToolError("CALLS_EXHAUSTED", "Use finish to submit within the time budget")
                state["calls"] += 1
            # Persist reservations before potentially long-running project operations.
            write_json(private / "state.json", state)
            if not isinstance(op, str):
                raise ValueError("send one JSON object with an op string")
            fields = {k: v for k, v in action.items() if k != "op"}
            if op == "help":
                result = (root / "TOOLS.md").read_text(encoding="utf-8")
            elif op == "finish":
                result = finish(root, config, state, action)
            elif config["arm"] == "ainpl":
                result = native_action(config, state, op, fields)
            else:
                result = python_action(root / "project", config, op, fields)
            reply = {"ok": True, "result": result}
        except ToolError as exc:
            reply = {"ok": False, "error": exc.error}
        except (ValueError, TypeError, KeyError, AttributeError, OSError, EOFError, subprocess.SubprocessError) as exc:
            reply = {"ok": False, "error": {"code": "TOOL_ERROR", "message": str(exc)}}
        stop = stamp()
        elapsed_ms = round((stop["monotonic_ns"] - state["start"]["monotonic_ns"]) / 1e6, 3)
        reply["budget"] = {"calls_used": state["calls"], "calls_left": call_limit - state["calls"],
                           "seconds_left": max(0, math.ceil(SECONDS - elapsed_ms / 1000))}
        write_json(private / "state.json", state)
        log(private, {"event": "reply", "seq": seq, **stop, "elapsed_ms": elapsed_ms, "calls": state["calls"], "reply": reply})
        return reply


def main():
    parser = argparse.ArgumentParser(description="Send one cap-review participant tool request.")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("action", nargs="?", help="one JSON object, optionally supplied over stdin")
    args = parser.parse_args()
    reply = dispatch(args.workspace, args.action if args.action is not None else sys.stdin.read())
    print(json.dumps(reply, separators=(",", ":"), ensure_ascii=False, allow_nan=False))
    return 0 if reply["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
