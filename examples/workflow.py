#!/usr/bin/env python3
"""Change a discount policy in a temporary store via the public AINPL interface."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def show(label, value):
    print(f"{label}: {json.dumps(value, sort_keys=True)}")


def workflow(binary, directory):
    command = [str(binary), "--store", str(directory / "program")]

    def request(op, **fields):
        completed = subprocess.run(
            [*command, "api"],
            input=json.dumps({"op": op, **fields}) + "\n",
            text=True,
            capture_output=True,
            check=True,
        )
        return json.loads(completed.stdout)

    def call(op, **fields):
        reply = request(op, **fields)
        if not reply["ok"]:
            raise RuntimeError(f"{op}: {reply['error']}")
        return reply["result"]

    call("init")
    tx = call("begin_transaction")["tx"]
    example = Path(__file__).with_name("discount.json")
    program = json.loads(example.read_text(encoding="utf-8"))
    for function in program["functions"].values():
        call("create_function", tx=tx, function=function)
    before = call("commit_transaction", tx=tx)["revision"]
    show("Discount policy", call("inspect_symbol", id="f_cap"))
    show("Payable dependencies", call("get_dependencies", id="f_pay"))
    old_value = call("run", id="f_pay", args=[95])

    tx = call("begin_transaction")["tx"]
    call(
        "replace_implementation", tx=tx, id="f_cap",
        body="if x < 0 then 0 else if x > 80 then 80 else x",
    )
    show("Impact of the proposed 80% cap", call("get_impact", tx=tx, id="f_cap"))
    validation = call("validate", tx=tx)
    if not validation["valid"]:
        raise RuntimeError(validation["diagnostics"])
    show("Contract evidence", call("verify", tx=tx, id="f_cap"))
    after = call("commit_transaction", tx=tx)["revision"]
    show("Published policy change", call("diff_revisions", **{"from": before, "to": after}))
    new_value = call("run", id="f_pay", args=[95])

    tx = call("begin_transaction")["tx"]
    call("replace_implementation", tx=tx, id="f_cap", body="true")
    invalid = call("validate", tx=tx)
    rejected = request("commit_transaction", tx=tx)
    if invalid["valid"] or rejected["ok"]:
        raise RuntimeError("The ill-typed policy passed validation or was committed")
    show("Invalid replacement", invalid["diagnostics"])
    show("Rejected publication", rejected["error"]["code"])
    call("rollback_transaction", tx=tx)
    recovered_value = call("run", id="f_pay", args=[95])

    artifact = directory / "discount.wasm"
    subprocess.run([*command, "build", str(artifact)], capture_output=True, check=True)
    standalone = subprocess.check_output([
        "node", "-e",
        "const bytes = require('node:fs').readFileSync(process.argv[1]);"
        "const { exports } = new WebAssembly.Instance(new WebAssembly.Module(bytes));"
        "console.log(exports.f_pay(95));",
        str(artifact),
    ], text=True)
    values = [old_value, new_value, recovered_value, int(standalone)]
    if values != [5, 20, 20, 20]:
        raise RuntimeError(f"Unexpected payable percentages {values}")
    show("Payable percent on a requested 95% discount", {
        "before": old_value, "after": new_value,
        "after_rollback": recovered_value, "standalone_wasm": int(standalone),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary", type=Path,
        default=Path(__file__).resolve().parents[1] / "target" / "debug" / "ainpl",
        help="AINPL executable (defaults to the local debug build)",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="ainpl-example-") as work:
        workflow(args.binary.resolve(), Path(work))
