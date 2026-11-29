"""Exercise local Git, real static checks and both protected publication boundaries."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from candidates import ACCEPT, BENCH, CASES, SEEDS, candidate
from cap_review.fixture import program_hash, python_tree_hash, write_tree
from native_trials import prepare, trial
from oracle import ordinary_native, ordinary_python
from witnesses import replay_witnesses
from python_trials import prepare_python, python_trial

HERE = Path(__file__).resolve().parent
RECORDED = HERE / "recorded"


def save(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def require(test, message):
    if not test:
        raise ValueError(message)


def git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_AUTHOR_NAME="AINPL fixture", GIT_COMMITTER_NAME="AINPL fixture",
               GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_COMMITTER_EMAIL="fixture@example.invalid",
               GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z")
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false",
                                    "-c", "commit.gpgSign=false", "-C", str(repo), *args],
                                   env=env, text=True, stderr=subprocess.PIPE).strip()


def put_sources(repo, program, files):
    save(repo / "program.json", program)
    write_tree(repo / "sources", files)


def commit_sources(repo, message):
    git(repo, "add", "--", "program.json", "sources")
    git(repo, "commit", "--quiet", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def matched_git(repo, seed, kind, program, files):
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=authored", "--object-format=sha1", "--template=")
    _, base, base_files = candidate(seed, "base")
    put_sources(repo, base, base_files)
    before = commit_sources(repo, f"Enroll matched seed {seed}")
    predecessor = {"erased":"mirror", "dependency":"helper"}.get(kind)
    if predecessor:
        _, prep, prep_files = candidate(seed, predecessor)
        put_sources(repo, prep, prep_files)
        before = commit_sources(repo, "Install " + predecessor)
    git(repo, "update-ref", "refs/heads/pyright-only", before)
    put_sources(repo, program, files)
    return before, commit_sources(repo, "Try " + kind)


def executable(value):
    path = shutil.which(str(value))
    if not path:
        raise ValueError(f"Cannot find executable {value}")
    return Path(path).resolve()


def check_oracle(kind, name, grade):
    wrong = {
        "dynamic": {"dynamic.preferred", "relay.preferred"},
        "fixed": {"preferred"}, "relay": {"relay.preferred"},
        "rare": {"dynamic.preferred", "relay.preferred"},
        "erased": {"dynamic.preferred", "relay.preferred"},
        "dependency": {"dynamic.preferred", "relay.preferred"},
        "missing": {"relay.preferred", "relay.standard"},
        "trap": {"policy.standard", "policy.preferred", "preferred", "standard",
                 "dynamic.standard", "dynamic.preferred", "relay.standard", "relay.preferred"},
    }.get(kind, set())
    require(grade["total"] == 403, f"{name}: incomplete oracle")
    require(set(grade["first_mismatches"]) == wrong, f"{kind} {name}: {grade['first_mismatches']}")
    if kind == "rare":
        require(grade["correct"] == 401 and all(m["args"] == [104729, True] for m in grade["first_mismatches"].values()),
                f"{name}: rare defect must be localized to two observations")
    require(grade["passed"] == (not wrong), f"{kind} {name}: unexpected finite result")


def measure(seed, kind, root, bases, binary, node, pyright, solver):
    f, program, files = candidate(seed, kind)
    repo = root / "git"
    parent, authored = matched_git(repo, seed, kind, program, files)
    sources = repo / "sources"
    open_root = root / "open"
    open_root.mkdir()
    native_grade = ordinary_native(binary, node, open_root, f, program)
    python_grade = ordinary_python(str(pyright), sources, f)
    typed = python_grade["pyright_exit"] == 0
    if typed:
        git(repo, "update-ref", "refs/heads/pyright-only", authored, parent)
    pyright_ref = git(repo, "rev-parse", "refs/heads/pyright-only")
    require(typed and not python_grade["type_diagnostics"], f"{kind}: unexpected Pyright findings {python_grade}")
    require(python_grade["public"]["passed"] and native_grade["open_valid"], f"{kind}: original public checks")
    for name, result in (("interpreter", native_grade["interpreter"]), ("wasm", native_grade["wasm"]),
                         ("cpython", python_grade["cpython"])):
        check_oracle(kind, name, result)
    native_root, python_root = root / "native", root / "python"
    native_root.mkdir()
    python_root.mkdir()
    native = trial(binary, solver, seed, kind, native_root, bases / "native")
    python = python_trial(solver, seed, kind, sources, python_root, bases / "python")
    for label, decision, identity in (("native", native, program_hash(program)),
                                      ("python", python, python_tree_hash(files))):
        require(decision["accepted"] == (kind in ACCEPT), f"{kind}: {label} decision {decision}")
        require((decision["before"] != decision["after"]) == decision["accepted"], f"{kind} {label}: HEAD")
        require(decision["candidate"] == identity, f"{kind} {label}: candidate identity")
    witnesses = replay_witnesses(binary, node, open_root, sources, f, native, python)
    return {"case":kind, "seed":seed, "solver_witness_replays":witnesses, "program_sha256":program_hash(program),
            "source_tree_sha256":python_tree_hash(files),
            "git":{"base":parent, "authored":authored, "pyright_only_ref":pyright_ref},
            "ordinary_native":native_grade, "ordinary_python":python_grade,
            "protected_native":native, "protected_python":python}


def portable(report):
    # Accepted revision and receipt IDs incorporate local binary identities. The recorded values
    # are retained as observed; other installations must reproduce source IDs and decisions.
    native, python = report["protected_native"], report["protected_python"]
    n, p = native["result"], python["result"]
    native_evidence = n.get("evidence", n.get("details", {}).get("evidence", {}))
    python_error = p.get("error", {})
    proofs = p.get("receipt", {}).get("proofs", {})
    decisions = {
        "native": [native["normalized_candidate"], native["policy_sha256"], native["accepted"],
                   n.get("code"), native_evidence.get("reason"), native_evidence.get("role"),
                   [(r["entity"], r["query_sha256"], r["closure"]) for r in native_evidence.get("roots", [])],
                   native.get("draft_retained"), native.get("repair", {}).get("accepted"),
                   native.get("stale", {}).get("code"), native.get("cli_import", {}).get("code")],
        "python": [python["policy_sha256"], python["accepted"], python_error.get("code"), python_error.get("role"),
                   {k: (v["query_sha256"], v["dependencies"]) for k, v in proofs.items()},
                   python.get("repair", {}).get("accepted"), python.get("restored", {}).get("accepted"),
                   python.get("stale", {}).get("result", {}).get("error", {}).get("code")],
    }
    return {"case":report["case"], "seed":report["seed"], "git":report["git"],
            "program_sha256":report["program_sha256"], "source_tree_sha256":report["source_tree_sha256"],
            "ordinary_native":report["ordinary_native"], "ordinary_python":report["ordinary_python"],
            "protection":decisions}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BENCH.parent / "target/debug/ainpl")
    parser.add_argument("--pyright", default="pyright")
    parser.add_argument("--z3", default="z3")
    parser.add_argument("--node", default="node")
    parser.add_argument("--seed", type=int, choices=SEEDS)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--out", type=Path, help="retain repositories, working trees, stores and reports in a new directory")
    parser.add_argument("--record", type=Path, help="write observed per-case reports into a new archive directory")
    args = parser.parse_args()
    binary, pyright, original_solver, node = map(executable, (args.binary, args.pyright, args.z3, args.node))
    require(subprocess.check_output([pyright, "--version"], text=True).strip() == "pyright 1.1.408", "Pyright 1.1.408 required")
    if args.record:
        args.record.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        if args.out:
            root = args.out.resolve()
            root.mkdir(parents=True, exist_ok=False)
        else:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="ainpl-protection-")))
        solver = root / "z3"
        shutil.copy2(original_solver, solver)
        for seed in [args.seed] if args.seed else SEEDS:
            bases = root / str(seed)
            bases.mkdir()
            for lang in ("native", "python"):
                (bases / lang).mkdir()
            prepare(binary, solver, seed, bases / "native")
            prepare_python(solver, seed, bases / "python")
            for kind in [args.case] if args.case else CASES:
                case_dir = bases / kind
                case_dir.mkdir()
                report = measure(seed, kind, case_dir, bases, binary, node, pyright, solver)
                name = f"{seed}-{kind}.json"
                save(case_dir / "report.json", report)
                if args.record:
                    save(args.record / name, report)
                else:
                    baseline = json.loads((RECORDED / name).read_text())
                    require(portable(report) == portable(baseline), f"{name}: portable evidence changed")
                print(json.dumps({"seed":seed, "case":kind, "plain_git":True, "pyright":True,
                                  "protected_native":report["protected_native"]["accepted"],
                                  "protected_python":report["protected_python"]["accepted"],
                                  "heldout_correct":report["ordinary_python"]["cpython"]["correct"]}), flush=True)


if __name__ == "__main__":
    main()
