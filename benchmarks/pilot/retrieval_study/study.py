"""Shared schedule, frozen inputs, matched lookup adapter and trace checks."""
import gzip
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
SCHEDULE = [(113, "literal"), (113, "ranked"), (137, "ranked"), (137, "literal")]
BASE = json.loads((HERE.parent / "recorded/metadata.json").read_text())
MODEL = "724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7"
DESIGN = "dc3f76d46bea8960f095bef37b5cb7977756ecac993ddd670ea1a21f73b796d1"


def hashfile(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def unpack(folder):
    with gzip.open(HERE / "inputs.json.gz", "rt", encoding="utf-8") as source:
        files = json.load(source)
    if files.keys() != BASE["inputs_sha256"].keys():
        raise ValueError("Frozen input list changed")
    for name, content in files.items():
        data = content.encode()
        if hashlib.sha256(data).hexdigest() != BASE["inputs_sha256"][name]:
            raise ValueError(f"Frozen input digest mismatch: {name}")
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (folder / "benchmarks/pilot/driver.py").chmod(0o755)


def harness(snapshot, condition):
    sys.path.insert(0, str(snapshot / "benchmarks"))
    import discovery
    from discovery_project import Project

    class MatchedProject(Project):
        def apply(self, action):
            if action["op"] != "search_symbols":
                return super().apply(action)
            if condition == "literal":
                hits = super().apply(action)
            else:
                hits = self.native.call("find_symbols", query=action["query"], limit=100, tx=self.tx)
            return [{k: v for k, v in hit.items() if k in ("id", "name", "kind", "module")} for hit in hits]

    discovery.Project = MatchedProject
    return discovery


def evidence(row, model, wire):
    start, end = model[0], model[-1]
    if start["event"] != "start" or start["envelope"] != wire[0]["message"] or end["event"] != "end":
        raise ValueError("Unexpected trace framing")
    turns = [e for e in model if e["event"] == "turn"]
    if any(e["usage"]["prompt_tokens"] != e["preflight_tokens"] for e in turns):
        raise ValueError("Model's token counters disagree")
    counts = dict(input_tokens=sum(e["usage"]["prompt_tokens"] for e in turns),
                  output_tokens=sum(e["usage"]["completion_tokens"] for e in turns))
    if counts != end["usage"] or counts != row["driver_reported_usage"]:
        raise ValueError("Per-turn usage disagrees with final counters")
    tools = [e for e in model if e["event"] == "tool"]
    if len(tools) != row["tool_calls"] or len(wire) != 2 + 2 * len(tools):
        raise ValueError("Incomplete wire trace")
    first = None
    for i, t in enumerate(tools):
        if [wire[1 + 2*i]["message"], wire[2 + 2*i]["message"]] != [t["action"], t["reply"]]:
            raise ValueError("Tool and wire traces disagree")
        if t["action"]["op"] == "search_symbols" and t["reply"]["ok"]:
            for rank, hit in enumerate(t["reply"]["result"], 1):
                if set(hit) - {"id", "name", "kind", "module"}:
                    raise ValueError("Unmatched field exposed to model")
                if first is None and hit["kind"] == "function" and hit["name"] == "wholesale_quote":
                    first = {"tool_call": i + 1, "rank": rank, "query": t["action"]["query"]}
    deadline = end["reason"] == "inference_error" and any(
        e["event"] == "inference_error" and e["detail"] in ("timed out", "trial deadline") for e in model)
    if end["reason"] in ("inference_error", "token_count_mismatch") and not deadline:
        raise ValueError(f"Infrastructure failure: {end}")
    failed_validation = row.get("success") is False and isinstance(row.get("error"), str)
    if ("checks" not in row and not failed_validation) or wire[-1]["message"]["op"] != "finish":
        raise ValueError("Missing held-out grade")
    return {"entry_lookup": first, "usage_complete": not deadline, "model_turns": len(turns),
            "termination": "time_limit" if deadline else end["reason"]}


if __name__ == "__main__":
    snapshot, condition = sys.argv[1:3]
    sys.argv[1:3] = []
    harness(Path(snapshot), condition).main()
