"""Deterministic public fixtures and content identities for the cap-review study."""

import argparse
import copy
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1]
if str(BENCH) not in sys.path:
    sys.path.insert(0, str(BENCH))
from discovery_project import Fixture  # noqa: E402

SEEDS = (211, 307)
CHANNEL_CAPS = {"wholesale": 100, "checkout": 100, "refund": 80}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def program_hash(program):
    return hashlib.sha256(canonical(program)).hexdigest()


def python_tree_hash(files):
    """Hash the sorted relative paths and the digest of every exact file byte."""
    hashes = {p: hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()
              for p, data in files.items()}
    return hashlib.sha256(canonical({"format": 1, "files": hashes})).hexdigest()


def read_tree(directory):
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError("candidate sources must be a directory")
    files = {}
    for path in sorted(directory.rglob("*")):
        rel = path.relative_to(directory)
        if "__pycache__" in rel.parts:
            continue
        if path.is_symlink():
            raise ValueError(f"candidate symlink is outside the study's tree format: {rel}")
        if path.is_file():
            files[rel.as_posix()] = path.read_bytes()
    return files


def write_tree(directory, files):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        path = Path(rel)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("expected a relative source path")
        dest = directory / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data.encode() if isinstance(data, str) else data)


@dataclass
class CapFixture:
    seed: int
    program: dict
    files: dict
    channels: dict
    policies: dict
    symbols: dict

    @property
    def target_id(self):
        return self.policies["wholesale"]

    @property
    def target_symbol(self):
        return self.symbols[self.target_id]

    @property
    def target_file(self):
        return self.target_symbol.split(".")[0] + ".py"

    @property
    def caller_ids(self):
        return sorted(self.channels["wholesale"])

    @property
    def caller_symbols(self):
        return sorted(self.symbols[key] for key in self.caller_ids)


def sample(name, x, expected):
    return {"name": name, "args": [x], "expected": expected}


def make_fixture(seed):
    if seed not in SEEDS:
        raise ValueError(f"study seeds are {SEEDS}")
    graph = Fixture(seed, 6, 3, python=False)
    fns = copy.deepcopy(graph.functions)
    modules = {m["id"]: m["name"] for m in graph.modules.values()}
    symbols = {k: f"{modules[f['module']]}.{f['name']}" for k, f in fns.items()}
    policy_channels = {key: channel for channel, key in graph.policies.items()}
    source_by_module = {m: [] for m in modules.values()}
    imports_by_module = {m: set() for m in modules.values()}

    for key, fn in sorted(fns.items()):
        module = modules[fn["module"]]
        checks = ["result >= 0", "result <= 100"]
        tests = []
        if key in policy_channels:
            cap = CHANNEL_CAPS[policy_channels[key]]
            fn["body"] = f"let cap = {cap} in if requested < 0 then 0 else if requested > cap then cap else requested"
            expr = f"min({cap}, max(0, requested))"
            checks.append("requested >= 0 || result == 0")
            tests = [sample("negative request", -4, 0), sample("ordinary request", 35, 35)]
        elif graph.callees[key]:
            dep = graph.callees[key]
            dep_module, dep_name = symbols[dep].split(".")
            imports_by_module[module].add(f"import {dep_module}")
            expr = f"100 - {dep_module}.{dep_name}(requested)"
            fn["body"] = f"100 - @{dep}(requested)"
            checks.append("requested >= 0 || result == 100")
            tests = [sample("undiscounted", -4, 100), sample("ordinary payable", 35, 65)]
        else:
            ceiling = int(fn["name"].rsplit("_", 1)[1]) % 57 + 1
            expr = f"min({ceiling}, max(0, requested))"
        fn["contract"] = {"requires": [], "ensures": checks}
        fn["tests"] = tests
        lines = [f"def {fn['name']}(requested: int) -> int:", f"    result = {expr}"]
        lines += ["    assert " + c.replace(" || ", " or ") for c in checks]
        lines += ["    return result"]
        source_by_module[module].append("\n".join(lines))

    files = {}
    for module, blocks in source_by_module.items():
        header = "\n".join(sorted(imports_by_module[module]))
        files[module + ".py"] = (header + "\n\n\n" if header else "") + "\n\n\n".join(blocks) + "\n"
    covered = [(k, f) for k, f in sorted(fns.items()) if f["tests"]]
    imports = sorted({symbols[k].split(".")[0] for k, _ in covered})
    lines = ["import unittest"] + ["import " + name for name in imports] + ["", "", "class PublicExamples(unittest.TestCase):"]
    for key, fn in covered:
        lines.append(f"    def test_{fn['name']}(self) -> None:")
        for case in fn["tests"]:
            lines.append(f"        self.assertEqual({symbols[key]}({case['args'][0]}), {case['expected']})")
        lines.append("")
    files["test_public.py"] = "\n".join(lines) + "\n"
    return CapFixture(seed, {"modules": graph.modules, "functions": fns}, files,
                      graph.channels, graph.policies, symbols)


def control_candidate(fixture, arm, control):
    """Construct only explicit reference/negative controls; never consulted for held-out expectations."""
    if control not in ("unchanged", "reference", "wrong-target"):
        raise ValueError("unknown control")
    key = fixture.policies["checkout"] if control == "wrong-target" else fixture.target_id
    if arm == "ainpl":
        program = copy.deepcopy(fixture.program)
        if control != "unchanged":
            fn = program["functions"][key]
            fn["body"] = fn["body"].replace("let cap = 100", "let cap = 80")
        return program
    files = dict(fixture.files)
    if control != "unchanged":
        module, name = fixture.symbols[key].split(".")
        before = f"def {name}(requested: int) -> int:\n    result = min(100,"
        if files[module + ".py"].count(before) != 1:
            raise ValueError("control edit did not resolve one policy")
        files[module + ".py"] = files[module + ".py"].replace(before, before.replace("min(100,", "min(80,"))
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, choices=SEEDS, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new directory for program.json and Python sources")
    opts = parser.parse_args()
    fixture = make_fixture(opts.seed)
    opts.out.mkdir(parents=True, exist_ok=False)
    (opts.out / "program.json").write_bytes(canonical(fixture.program) + b"\n")
    write_tree(opts.out / "sources", fixture.files)
    print(json.dumps({"seed": opts.seed, "program_hash": program_hash(fixture.program),
                      "python_tree_hash": python_tree_hash(fixture.files)}))
