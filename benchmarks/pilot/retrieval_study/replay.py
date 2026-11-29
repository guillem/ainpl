"""Replay a complete wire trace through the frozen observer without running a model."""
import json
from types import SimpleNamespace
from study import harness


def replay(snapshot, binary, temp, seed, condition, wire):
    discovery = harness(snapshot, condition)
    def actions(_driver, task, _timeout):
        if task != wire[0]["message"]:
            raise ValueError("Original and replayed tasks disagree")
        for i in range(1, len(wire)-1, 2):
            reply = yield wire[i]["message"]
            if reply != wire[i+1]["message"]:
                raise ValueError(f"Tool reply differs at call {i//2 + 1}")
        yield wire[-1]["message"]
    discovery.external = actions
    args = SimpleNamespace(driver="driver.py", driver_timeout=70, max_calls=12, temp_dir=temp,
                           tokenizer=None, binary=binary)
    row = discovery.trial(args, "ainpl-semantic", seed, 12, 2, None)
    row["wall_ms"] = row["interaction_ms"] = None
    return row
