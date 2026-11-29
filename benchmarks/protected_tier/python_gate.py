#!/usr/bin/env python3
"""Publish a Python source tree only after its five enrolled route rules are proved.

Run with -I -B under a trusted Python interpreter. Proof translation never imports a candidate.
The accepted revision is local to this store and is independent of Git, CI, and Pyright.
"""
import argparse
import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from python_proof import Rejected, policy_check, prove


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def source_id(files):
    return digest(canonical({"format": 1, "files": {name: digest(data) for name, data in files.items()}}))


def read_json(path):
    return json.loads(path.read_bytes())


def source_files(root):
    supported = {}
    for p in sorted(root.iterdir()):
        if p.name in (".git", "__pycache__") and p.is_dir() and not p.is_symlink():
            continue
        if p.is_symlink() or not p.is_file() or not p.name.endswith(".py"):
            raise Rejected("UNSUPPORTED", "Only regular top-level Python sources can be published", file=p.name)
        raw = p.read_bytes()
        if len(raw) > 262144 or len(supported) >= 64:
            raise Rejected("UNSUPPORTED", "Source snapshot exceeds verifier limits")
        supported[p.name] = raw
    return supported


def check_location(source, store):
    if source == store or source in store.parents or store in source.parents:
        raise Rejected("STORE_ERROR", "Source tree and publication store must be separate directories")


def new_verifier(z3, expected_solver_sha256=None):
    try:
        solver_digest = digest(z3.read_bytes())
        if expected_solver_sha256 is not None and solver_digest != expected_solver_sha256:
            raise Rejected("EVIDENCE_UNAVAILABLE", "Solver executable differs from the enrolled digest")
        resp = subprocess.run([str(z3), "--version"], text=True, capture_output=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Rejected("EVIDENCE_UNAVAILABLE", "Pinned solver missing or inaccessible") from exc
    version = resp.stdout.strip()
    if not version.startswith("Z3 version "):
        raise Rejected("EVIDENCE_UNAVAILABLE", "Pinned executable did not identify as Z3")
    return {"method": "python-closed-tier-qf-lia-v1", "python": sys.version.split()[0],
            "implementation": sys.implementation.name,
            "interpreter_sha256": digest(Path(sys.executable).read_bytes()),
            "checker_sha256": digest(canonical({name: digest((HERE / name).read_bytes())
                                                for name in ("python_gate.py", "python_proof.py")})),
            "solver_sha256": solver_digest, "solver_version": version}


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sync_after_rename(directory, published_revision=None):
    try:
        sync_directory(directory)
    except OSError as exc:
        if published_revision is None:
            raise
        raise Rejected("HEAD_DURABILITY_UNKNOWN", "Publication is visible but directory sync failed",
                       published=True, revision=published_revision) from exc


def replace(path, raw, published_revision=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
        sync_after_rename(path.parent, published_revision)
    finally:
        tmp.unlink(missing_ok=True)


def immutable(path, raw):
    if path.exists():
        if path.read_bytes() != raw:
            raise Rejected("STORE_ERROR", "Existing content does not match its immutable identity")
    else:
        replace(path, raw)


def sha_value(value):
    return digest(canonical(value))


def stored(path, expected, label):
    value = read_json(path)
    if sha_value(value) != expected:
        raise Rejected("STORE_ERROR", f"Digest mismatch in {label}")
    return value


def pack(files):
    return {name: base64.b64encode(raw).decode("ascii") for name, raw in files.items()}


def unpack(tree):
    return {name: base64.b64decode(data, validate=True) for name, data in tree.items()}


def load_head(store):
    rev = (store / "HEAD").read_text().strip()
    if len(rev) != 64 or any(c not in "0123456789abcdef" for c in rev):
        raise Rejected("STORE_ERROR", "Invalid HEAD")
    obj = stored(store / "revisions" / (rev + ".json"), rev, "revision")
    if source_id(unpack(read_json(store / "trees" / (obj["candidate"] + ".json")))) != obj["candidate"]:
        raise Rejected("STORE_ERROR", "Current source digest mismatch")
    if set(obj.get("proofs", {})) != {"policy", "standard", "preferred", "dynamic", "relay"}:
        raise Rejected("STORE_ERROR", "Current revision has incomplete proof evidence")
    return rev, obj


@contextmanager
def locked(store):
    with (store / "publication.lock").open("a+b") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield


def enroll(store, sources, policy_path, z3):
    policy = read_json(policy_path)
    policy_check(policy)
    # Establish a new protected store atomically. Only trusted enrollment sets this configuration.
    if store.exists():
        raise Rejected("ALREADY_ENROLLED", "Expected a new protected store")
    store.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store.parent, prefix=".enroll-tier-") as staging:
        directory = Path(staging) / "new"
        directory.mkdir()
        for name in ("revisions", "trees"):
            (directory / name).mkdir()
        z3 = Path(os.path.abspath(z3))
        trust = {"policy": policy, "z3": str(z3), "verifier": new_verifier(z3)}
        replace(directory / "trust.json", canonical(trust))
        result = evaluate(directory, source_files(sources), trust, None, None)
        # A concurrent successful enrollment has a nonempty destination, so rename fails.
        os.rename(directory, store)
        sync_after_rename(store.parent, result["revision"])
    return result


def evaluate(store, files, trust, parent, current):
    candidate = source_id(files)
    policy_sha = sha_value(trust["policy"])
    try:
        proofs = prove(files, trust["policy"], Path(trust["z3"]))
    except Rejected as exc:
        exc.error.update(candidate=candidate, policy_sha256=policy_sha)
        raise
    receipt = {"format": 1, "parent": parent, "candidate": candidate, "policy_sha256": policy_sha,
               "verifier": trust["verifier"], "proofs": proofs}
    if current and candidate == current["candidate"]:
        # Reusing the revision still requires all full-domain checks to pass again.
        receipt["parent"] = current["parent"]
    revision = sha_value(receipt)
    immutable(store / "trees" / (candidate + ".json"), canonical(pack(files)))
    immutable(store / "revisions" / (revision + ".json"), canonical(receipt))
    # During initial enrollment HEAD is still in a private staging directory.
    replace(store / "HEAD", (revision + "\n").encode(), revision if current is not None else None)
    return {"ok": True, "revision": revision, "candidate": candidate, "policy_sha256": policy_sha, "receipt": receipt}


def publish(store, source, base):
    with locked(store):
        head, current = load_head(store)
        if base != head:
            raise Rejected("STALE_BASE", "Publication base differs from accepted revision", head=head, base=base)
        trust = read_json(store / "trust.json")
        if sha_value(trust["policy"]) != current["policy_sha256"] or trust["verifier"] != current["verifier"]:
            raise Rejected("STORE_ERROR", "Enrolled policy or verifier differs from the accepted revision")
        if new_verifier(Path(trust["z3"]), trust["verifier"]["solver_sha256"]) != trust["verifier"]:
            raise Rejected("EVIDENCE_UNAVAILABLE", "Pinned verifier or solver identity changed")
        return evaluate(store, source_files(source), trust, head, current)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "publish", "head"):
        sub = modes.add_parser(name)
        sub.add_argument("--store", type=Path, required=True)
        if name != "head":
            sub.add_argument("--sources", type=Path, required=True)
        if name == "init":
            sub.add_argument("--policy", type=Path, required=True)
            sub.add_argument("--z3", type=Path, required=True)
        if name == "publish":
            sub.add_argument("--base", required=True)
    args = parser.parse_args()
    try:
        store = args.store.resolve()
        if args.command == "head":
            revision, receipt = load_head(store)
            result = {"ok": True, "revision": revision, "candidate": receipt["candidate"],
                      "policy_sha256": receipt["policy_sha256"], "receipt": receipt}
        else:
            source = args.sources.resolve()
            check_location(source, store)
            result = enroll(store, source, args.policy, args.z3) if args.command == "init" else publish(store, source, args.base)
    except Rejected as exc:
        result = {"ok": False, "error": exc.error}
    except (OSError, ValueError, TypeError, KeyError, SyntaxError, RecursionError) as exc:
        result = {"ok": False, "error": {"code": "INVALID_INPUT_OR_STORE", "message": str(exc)}}
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
