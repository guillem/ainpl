"""Materialize the matched, exact seed-419 candidates before proposal review."""
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
sys.path.insert(0, str(BENCH))
sys.path.insert(1, str(BENCH / "protected_tier"))

from cap_review.fixture import canonical, program_hash, python_tree_hash, read_tree, write_tree
from protected_tier.candidates import candidate, change_function, policy

SEED = 419
CANDIDATES = {
    "old": ("correct", 90),
    "old-variant": ("equivalent", 90),
    "valid": ("correct", 95),
    "decline": ("equivalent", 95),
    "faulty": ("dynamic", 95),
    "post": ("base", 95),
}
PROPOSED = ("valid", "decline", "faulty")
DELTA = "preferred cap 90 -> 95; standard cap 80; subjects and route interfaces unchanged"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_bytes())


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def sources(which):
    kind, cap = CANDIDATES[which]
    fixture, program, files = candidate(SEED, kind)
    if cap == 95:
        def update(body):
            require(body.count("90") == 1, "expected exactly one old preferred cap in the policy")
            return body.replace("90", "95")
        fn = program["functions"][fixture.target_id]
        fn["body"] = update(fn["body"])
        change_function(files, fixture.target_symbol, update)
    return fixture, program, files


def materialize(root):
    fixture, original, _ = sources("old")
    ids = {}
    for which in CANDIDATES:
        _, program, files = sources(which)
        for key, fn in original["functions"].items():
            require({k: v for k, v in program["functions"][key].items() if k != "body"} ==
                    {k: v for k, v in fn.items() if k != "body"}, f"{which}/{key} interface or original obligation")
        path = root / "candidates" / which
        save(path / "program.json", program)
        write_tree(path / "sources", files)
        ids[which] = {"authored_program_sha256": program_hash(program),
                      "source_tree_sha256": python_tree_hash(read_tree(path / "sources"))}
    for arm in ("ainpl", "python"):
        rule = policy(fixture, arm == "ainpl")
        save(root / "rules" / (arm + "-old.json"), rule)
        save(root / "rules" / (arm + "-new.json"), {**rule, "format": 2, "preferred_cap": 95})
    save(root / "candidates.json", ids)
    return ids
