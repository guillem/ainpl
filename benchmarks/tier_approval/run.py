#!/usr/bin/env python3
"""Offline exact-candidate experiment; only public authority and archived signatures are used."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

from approval_cases import HERE, PROPOSED, digest, load, materialize, require, save
from publishers import Arm, brief


def executable(value):
    path = shutil.which(str(value))
    if not path:
        raise ValueError(f"Missing executable {value}")
    return Path(path).resolve()


def prepare(root, binary, solver, authority):
    arms = {}
    ids = {}
    private_solver = root / "private-z3"
    shutil.copy2(solver, private_solver)
    for name in ("ainpl", "python"):
        arm = Arm(name, root, binary, private_solver, authority)
        enrolled = arm.enroll()
        require(enrolled["authority"] == load(authority) and enrolled["rule"] == load(arm.rule("old")),
                f"{name} initial enrollment differs from frozen inputs")
        ids[name] = {"enrolled": brief(enrolled), "proposals": {}}
        for which in PROPOSED:
            proposal = arm.propose(arm.stage(which))
            require(proposal["base_state"] == enrolled["state"] and proposal["old_rule"] == enrolled["rule_id"] and
                    proposal["lineage"] == enrolled["authority"]["lineage"], "proposal used different trust inputs")
            if name == "python":
                require(proposal["candidate"] == load(root / "candidates.json")[which]["source_tree_sha256"],
                        "proposal scope differs from source tree")
            save(root / "proposals" / f"{name}-{which}.json", proposal)
            ids[name]["proposals"][which] = digest(proposal)
        require(arm.inspect() == enrolled, "proposal preparation mutated accepted state")
        arms[name] = arm
    save(root / "prepared.json", ids)
    return arms


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("materialize", "prepare", "replay"))
    parser.add_argument("--out", type=Path, required=True, help="new or empty trial directory")
    parser.add_argument("--authority", type=Path, default=HERE / "authority.json")
    parser.add_argument("--proposals", type=Path, default=HERE / "proposals")
    parser.add_argument("--decisions", type=Path, default=HERE / "decisions")
    parser.add_argument("--binary", default="target/debug/ainpl")
    parser.add_argument("--z3", default="z3")
    parser.add_argument("--pyright", default="pyright")
    parser.add_argument("--node", default="node")
    args = parser.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=True)
    require(not any(root.iterdir()), f"trial root must be empty: {root}")
    materialize(root)
    if args.action == "materialize":
        print(root / "candidates.json")
        return
    binary, solver = executable(args.binary), executable(args.z3)
    arms = prepare(root, binary, solver, args.authority.resolve(strict=True))
    if args.action == "prepare":
        print(root / "proposals")
        return
    for name in arms:
        for which in PROPOSED:
            filename = f"{name}-{which}.json"
            require(load(root / "proposals" / filename) == load(args.proposals / filename),
                    f"reconstructed proposal differs from the reviewed archive: {filename}")
    from transitions import run_trials
    from runtime_checks import check
    reports = {}
    for name, arm in arms.items():
        reports[name] = run_trials(arm, args.decisions)
        save(root / (name + "-transitions.json"), reports[name])
    result = check(root, arms, reports, executable(args.node), executable(args.pyright))
    result["tools"] = {"python": sys.version, "z3": version([solver, "--version"]), "node": version([args.node, "--version"]),
                       "pyright": version([args.pyright, "--version"]), "git": version(["git", "--version"]),
                       "ssh": version(["/usr/bin/ssh", "-V"]),
                       "system_ssh_keygen_sha256": hashlib.sha256(Path("/usr/bin/ssh-keygen").read_bytes()).hexdigest()}
    save(root / "verification.json", result)
    print(root / "verification.json")


def version(command):
    run = subprocess.run(command, capture_output=True, text=True, check=True)
    return (run.stdout or run.stderr).strip()


if __name__ == "__main__":
    main()
