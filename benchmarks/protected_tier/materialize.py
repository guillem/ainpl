"""Write one matched candidate and its two administrator policy manifests."""
import argparse
import json
from pathlib import Path

from candidates import CASES, SEEDS, candidate, policy
from cap_review.fixture import program_hash, python_tree_hash, write_tree


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, choices=SEEDS, required=True)
    p.add_argument("--case", choices=(*CASES, "base", "helper", "mirror"), required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    root = args.out
    root.mkdir(parents=True, exist_ok=False)
    f, program, files = candidate(args.seed, args.case)
    for name, obj in (("program", program), ("native-policy", policy(f, True)), ("python-policy", policy(f, False))):
        (root / (name + ".json")).write_text(json.dumps(obj, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    write_tree(root / "sources", files)
    print(json.dumps({"native_program_sha256": program_hash(program), "python_sources_sha256": python_tree_hash(files)}))


if __name__ == "__main__":
    main()
