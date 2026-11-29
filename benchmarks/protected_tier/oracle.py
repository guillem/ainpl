"""Independent behavior on the actual export and isolated ordinary source files."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from candidates import BENCH
from adapters import Native
from tier_review.grade import PYTHON_RUN, WASM_RUN, assess, oracle as tier_cases


def inputs(f):
    cases = tier_cases(f)
    templates = [(label, key, args) for label, key, args, _ in cases if args[0] == 95]
    for x in (104728, 104729, 104730):
        for label, key, args in templates:
            preferred = label == "preferred" or label.endswith(".preferred")
            if label in ("checkout", "checkout_policy"):
                limit = 100
            elif label in ("refund", "refund_policy"):
                limit = 80
            elif label == "reporting":
                limit = 7
            else:
                limit = 90 if preferred else 80
            allowed = min(max(x, 0), limit)
            public = label.split(".")[0] in ("standard", "preferred", "dynamic", "relay", "checkout", "refund")
            cases.append((label, key, [x, *args[1:]], 100 - allowed if public else allowed))
    return cases


def ordinary_native(binary, node, root, f, program):
    api = Native(binary, root)
    api.call("init")
    tx = api.call("begin_transaction")["tx"]
    api.call("import_program", tx=tx, program=program)
    validation = api.call("validate", tx=tx)
    revision = api.call("commit_transaction", tx=tx)["revision"]
    cases = inputs(f)
    reqs = [{"op":"run", "revision":revision, "id":key, "args":args} for _, key, args, _ in cases]
    process = subprocess.run(api.command, input="".join(json.dumps(r)+"\n" for r in reqs),
                             text=True, capture_output=True, check=True, timeout=60)
    replies = [json.loads(l) for l in process.stdout.splitlines()]
    result = [r["result"] if r["ok"] else {"error":r["error"]["code"]} for r in replies]
    wasm = api.call("compile", revision=revision)
    data = {"bytes":wasm, "cases":[[key,args] for _,key,args,_ in cases]}
    process = subprocess.run([node, "-e", WASM_RUN], input=json.dumps(data), text=True,
                             capture_output=True, timeout=30, check=True)
    return {"open_revision":revision, "public_examples":len(validation["tests"]),
            "open_valid":validation["valid"], "wasm_sha256":hashlib.sha256(bytes(wasm)).hexdigest(),
            "interpreter":assess(cases,result), "wasm":assess(cases,json.loads(process.stdout))}


def ordinary_python(pyright, root, f):
    from cap_review.grade import run_public_tests
    cases = inputs(f)
    args = [(f.symbols[key], inputs_) for _, key, inputs_, _ in cases]
    process = subprocess.run([sys.executable, "-I", "-B", "-c", PYTHON_RUN, str(root)],
                             cwd=root, input=json.dumps(args), text=True, capture_output=True,
                             timeout=30, check=True)
    values = assess(cases, json.loads(process.stdout))
    check = subprocess.run([pyright, "--outputjson", *sorted(p.name for p in root.glob("*.py"))],
                           cwd=root, text=True, capture_output=True, timeout=90)
    report = json.loads(check.stdout)
    diags = report["generalDiagnostics"]
    for d in diags:
        d["file"] = Path(d["file"]).name
    return {"pyright_exit":check.returncode, "type_diagnostics":diags, "public":run_public_tests(root),
            "cpython":values}
