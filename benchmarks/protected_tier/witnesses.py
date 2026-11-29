"""Replay actual solver witnesses against compiled Wasm, AINPL and CPython."""
import json
import subprocess
import sys

from adapters import Native
from tier_review.grade import PYTHON_RUN, WASM_RUN


def replay_witnesses(binary, node, open_root, sources, fixture, native, python):
    findings = []
    evidence = native["result"].get("details", {}).get("evidence", {})
    if evidence.get("status") == "disproven":
        findings.append(("native", evidence["role"], evidence["counterexample"]["args"]))
    error = python["result"].get("error", {})
    if error.get("code") == "COUNTEREXAMPLE":
        witness = error["witness"]
        args = [witness["requested"]]
        if "preferred" in witness:
            args.append(witness["preferred"])
        findings.append(("python", error["role"], args))
    if not findings:
        return []
    api = Native(binary, open_root)
    cases = [(fixture.roles[role], args) for _, role, args in findings]
    requests = "".join(json.dumps({"op":"run","id":key,"args":args}) + "\n" for key,args in cases)
    interpreter = subprocess.run(api.command, input=requests, text=True, capture_output=True, check=True, timeout=30)
    native_values = [json.loads(line) for line in interpreter.stdout.splitlines()]
    wasm = subprocess.run([node,"-e",WASM_RUN], input=json.dumps({"bytes":api.call("compile"), "cases":cases}),
                          text=True, capture_output=True, check=True, timeout=30)
    symbols = [(fixture.symbols[key], args) for key, args in cases]
    py = subprocess.run([sys.executable,"-I","-B","-c",PYTHON_RUN,str(sources)], cwd=sources,
                        input=json.dumps(symbols),text=True,capture_output=True,check=True,timeout=30)
    out = []
    for (source, role, args), ni, wa, pyval in zip(findings,native_values,json.loads(wasm.stdout),json.loads(py.stdout)):
        nv = ni["result"] if ni["ok"] else {"error":ni["error"]["code"]}
        tier = args[1] if len(args) == 2 else role == "preferred"
        discount = max(0, min(args[0], 90 if tier else 80))
        expected = discount if role == "policy" else 100 - discount
        results = [nv, wa, pyval]
        if any(type(r) is int and r == expected for r in results):
            raise ValueError(f"{source} witness did not reproduce the reported violation: {results}")
        if not (all(type(r) is int and r == nv for r in results) or all(isinstance(r,dict) and "error" in r for r in results)):
            raise ValueError(f"runtimes disagree on {source} witness: {results}")
        out.append({"source":source,"role":role,"args":args,"expected":expected,
                    "interpreter":nv,"wasm":wa,"cpython":pyval})
    if len(out) != len(findings):
        raise ValueError("missing runtime response when replaying witness")
    return out
