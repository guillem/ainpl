"""Content-address and inspect the exact materials from a participant gateway."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from adapters import Native
from cap_review.fixture import canonical, program_hash, python_tree_hash, read_tree


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(actual, expected, what):
    if actual != expected:
        raise ValueError(f"{what}: expected {expected!r}, got {actual!r}")


def changes(before, after):
    return {"put": {k: v for k, v in sorted(after.items()) if k not in before or before[k] != v},
            "remove": sorted(before.keys() - after.keys())}


def trace_metrics(data):
    events = [json.loads(line) for line in data.splitlines()]
    requests = [e for e in events if e["event"] == "request"]
    replies = [e for e in events if e["event"] == "reply"]
    require([e["seq"] for e in requests], [e["seq"] for e in replies], "request/reply sequence")
    ops = [e["request"]["op"] for e in requests]
    stages = Counter()
    edits = {"edit", "write", "apply_edits", "update_signature", "replace_projection",
             "replace_implementation", "add_test", "update_contract", "import_program",
             "create_function", "create_module", "create_type", "rename_symbol", "move_symbol",
             "update_type_cases"}
    checks = {"validate", "tests", "diagnostics", "run", "verify", "compile", "diff_revisions"}
    lifecycle = {"help", "finish", "begin_transaction", "rollback_transaction", "commit_transaction"}
    for op in ops:
        stages["edits" if op in edits else "checks" if op in checks else
               "setup_and_submission" if op in lifecycle else "navigation"] += 1
    return {"calls": len(ops), "stages": dict(stages), "operations": ops,
            "gateway_ms": round((replies[-1]["monotonic_ns"] - requests[0]["monotonic_ns"]) / 1e6, 3)
            if requests else 0,
            "tool_errors": [r["seq"] for r in replies if not r["reply"]["ok"]],
            "batches": [{"seq": e["seq"], "items": len(e["request"]["edits"])}
                        for e in requests if e["request"]["op"] == "apply_edits"],
            "normalized_request_bytes": sum(len(canonical(e["request"])) for e in requests),
            "normalized_reply_bytes": sum(len(canonical(e["reply"])) for e in replies)}


def capture(work, seed, output, counters):
    """Operator step. Participants do not receive this file or the oracle."""
    from fixture import make_fixture
    private = work / "private"
    pinned = private / "candidate"
    manifest = read_json(pinned / "manifest.json")
    cfg = read_json(private / "config.json")
    fixture = make_fixture(seed)
    output.mkdir(parents=True, exist_ok=True)
    terminal = manifest["submission"] or {}
    sub = {"seed": seed, "arm": cfg["arm"], "submitted": manifest["submitted"],
           "reason": manifest["reason"], "submission": terminal, "affected": terminal.get("affected", []),
           "transitive": terminal.get("transitive", []), "identity": manifest.get("pinned_identity", manifest["identity"])}
    if cfg["arm"] == "python":
        sources = {k: b.decode("utf-8") for k, b in read_tree(pinned / "sources").items()}
        require(python_tree_hash(sources), sub["identity"], "pinned source tree")
        sub["base"] = python_tree_hash(fixture.files)
        sub["sources"] = changes(fixture.files, sources)
    else:
        api = Native(Path(cfg["binary"]), Path(cfg["store"]).parent)
        sub.update(base=cfg["initial_revision"], revision=manifest["revision"])
        chain = []
        revision = sub["revision"]
        while revision != sub["base"]:
            parent = read_json(Path(cfg["store"]) / "revisions" / (revision + ".json"))["parent"]
            if parent is None:
                raise ValueError("candidate does not descend from the seed")
            before = api.call("export_program", revision=parent)
            after = api.call("export_program", revision=revision)
            delta = {k: changes(before.get(k, {}), after.get(k, {})) for k in before.keys() | after.keys()
                     if before.get(k, {}) != after.get(k, {})}
            chain.append({"revision": revision, "delta": delta})
            revision = parent
        sub["history"] = chain[::-1]
        if (pinned / "open-draft.json").exists():
            sub["draft"] = read_json(pinned / "open-draft.json")
            require(program_hash(sub["draft"]), sub["identity"], "pinned draft")
        else:
            require(program_hash(api.call("export_program", revision=sub["revision"])), sub["identity"], "pinned export")
    save(output / "submission.json", sub)
    raw = (private / "events.jsonl").read_bytes()
    public = raw.replace(str(work / "project").encode(), b"<project>")
    (output / "actions.jsonl").write_bytes(public)
    save(output / "observation.json", {"session": read_json(counters), "gateway": trace_metrics(public),
                                       "original_trace_sha256": sha(raw), "trace_sha256": sha(public)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--session-counters", type=Path, required=True)
    args = parser.parse_args()
    capture(args.workspace.resolve(), args.seed, args.out, args.session_counters)
