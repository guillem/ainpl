"""Exercise the preferred-tier publication contract through the real AINPL CLI and JSONL API."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

try:
    from .candidates import ACCEPT, candidate, policy
except ImportError:
    from candidates import ACCEPT, candidate, policy
from cap_review.fixture import program_hash


def equal(value, expected, what):
    if value != expected:
        raise ValueError(f"{what}: expected {expected!r}, observed {value!r}")


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def result(envelope):
    if not envelope["ok"]:
        raise RuntimeError(f"Unexpected AINPL error: {envelope['error']}")
    return envelope["result"]


def cli(binary, store, *args):
    proc = subprocess.run([str(binary), "--store", str(store), "--compact", *map(str, args)],
                          text=True, capture_output=True, timeout=30)
    response = json.loads(proc.stdout.strip() or proc.stderr.strip())
    equal(proc.returncode, 0 if response["ok"] else 1, "CLI exit code")
    return response


class Session:
    def __init__(self, binary, store):
        self.command = [str(binary), "--store", str(store), "api"]

    def __enter__(self):
        self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        return self

    def __exit__(self, *exc):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=10)
        finally:
            self.proc.stdout.close()

    def request(self, op, **fields):
        self.proc.stdin.write(json.dumps({"op": op, **fields}) + "\n")
        self.proc.stdin.flush()
        return json.loads(self.proc.stdout.readline())

    def call(self, op, **fields):
        return result(self.request(op, **fields))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def object_at(store, directory, digest):
    raw = (store / directory / (digest + ".json")).read_bytes()
    equal(sha(raw), digest, f"{directory} object digest")
    return json.loads(raw)


def snapshot(store, revision):
    """Reassemble canonical serde Program field order from the actual content-addressed records."""
    manifest = object_at(store, "revisions", revision)
    program = {}
    for table in ("types", "modules", "functions"):
        if table != "types" or manifest.get(table):
            program[table] = {k: object_at(store, "entities", h) for k, h in sorted(manifest[table].items())}
    raw = json.dumps(program, indent=2, ensure_ascii=False) + "\n"
    return program, sha(raw.encode()), manifest


def checked_head(api, store):
    metadata = api.call("get_protection")
    equal(metadata["protected"], True, "protection marker")
    revision = metadata["revision"]
    equal(revision, api.call("head")["revision"], "reported HEAD")
    program, digest, manifest = snapshot(store, revision)
    equal(program, api.call("export_program", revision=revision), "export of accepted snapshot")
    for reference, label in (("trust_sha256", "trust"), ("receipt_sha256", "receipt")):
        equal(manifest["protection"][reference], metadata[reference], f"manifest {reference}")
        equal(object_at(store, "protection", metadata[reference]), metadata[label], label)
    receipt = metadata["receipt"]
    equal(receipt["candidate_sha256"], digest, "exact accepted candidate")
    equal(receipt["trust_sha256"], metadata["trust_sha256"], "enrolled trust")
    for key in ("policy_sha256", "verifier", "verifier_sha256", "solver_sha256"):
        equal(receipt[key], metadata["trust"][key], f"enrolled {key}")
    equal(receipt["evidence"]["status"], "proven", "proof status")
    expected = {v for k, v in metadata["trust"]["policy"].items() if k != "format"}
    roots = receipt["evidence"]["roots"]
    equal(len(roots), 5, "proof count")
    equal({r["entity"] for r in roots if r["violation_query"] == "unsat"}, expected, "proved subjects")
    return metadata


def prepare(binary, solver, seed, root):
    root.mkdir(parents=True, exist_ok=True)
    store = root / "store"
    if store.exists():
        raise ValueError("enrollment requires a new fixture store")
    f, program, _ = candidate(seed, "base")
    write(root / "base.json", program)
    write(root / "policy.json", policy(f, True))
    result(cli(binary, store, "init"))
    ordinary = result(cli(binary, store, "import", root / "base.json"))["revision"]
    result(cli(binary, store, "protect-tier", root / "policy.json", solver))
    with Session(binary, store) as api:
        enrolled = checked_head(api, store)
        equal(enrolled["trust"]["policy"], policy(f, True), "enrolled role mapping")
        equal(snapshot(store, ordinary)[0], api.call("export_program"), "enrolled current program")
        _, _, manifest = snapshot(store, enrolled["revision"])
        equal(manifest["parent"], ordinary, "enrollment parent")


def normalized_snapshot(binary, root, authored):
    # This unprotected control uses ordinary validation and canonicalization for the exact
    # same candidate. Its entity bytes are independent of the protected receipt or proof.
    store = root / "normalization-store"
    path = root / "candidate.json"
    write(path, authored)
    result(cli(binary, store, "init"))
    revision = result(cli(binary, store, "import", path))["revision"]
    program, digest, _ = snapshot(store, revision)
    return program, digest


@contextmanager
def offline(solver, active):
    if not active:
        yield
        return
    if solver.is_symlink() or not solver.is_file():
        raise ValueError("outage test requires an experiment-private regular Z3 copy")
    with tempfile.TemporaryDirectory(dir=solver.parent, prefix="outage-") as backup:
        path = Path(backup) / "z3"
        solver.rename(path)
        try:
            yield
        finally:
            path.rename(solver)


def stage(api, binary, kind, f, program, root):
    tx = api.call("begin_transaction")["tx"]
    if kind == "erased":
        # Ask AINPL's own projector for this full replacement declaration, then stage it
        # as an ordinary scoped edit against the published mirror in the measured draft.
        with Session(binary, root / "normalization-store") as ordinary:
            projection = ordinary.call("project", id=f.roles["dynamic"])
        api.call("replace_projection", tx=tx, id=f.roles["dynamic"], text=projection)
        entry = "JSONL replace_projection + commit_transaction"
    elif kind == "dependency":
        api.call("replace_implementation", tx=tx, id="f_order_tier", body=program["functions"]["f_order_tier"]["body"])
        changes = api.call("diff_revisions", tx=tx, **{"from":api.call("head")["revision"]})["changes"]
        equal([(c["id"], c["fields"]) for c in changes], [("f_order_tier", ["body"])], "helper-only mutation")
        entry = "JSONL replace_implementation + commit_transaction"
    else:
        api.call("import_program", tx=tx, program=program)
        entry = "JSONL import_program + commit_transaction"
    return tx, entry


def trial(binary, solver, seed, kind, root, base_root):
    root.mkdir(parents=True, exist_ok=True)
    store = root / "store"
    shutil.copytree(base_root / "store", store)
    f, program, _ = candidate(seed, kind)
    normalized, serde_digest = normalized_snapshot(binary, root, program)
    supplemental = {}
    with Session(binary, store) as api:
        enrolled = checked_head(api, store)
        if kind in ("erased", "dependency"):
            pre = "mirror" if kind == "erased" else "helper"
            _, prior, _ = candidate(seed, pre)
            write(root / "prerequisite.json", prior)
            published = result(cli(binary, store, "import", root / "prerequisite.json"))["revision"]
            prereq = checked_head(api, store)
            equal(prereq["trust_sha256"], enrolled["trust_sha256"], "prerequisite trust")
            equal(published, prereq["revision"], "prerequisite HEAD")
            supplemental["prerequisite"] = {"kind":pre,"revision":published,"receipt_sha256":prereq["receipt_sha256"]}
        before = checked_head(api, store)
        stale = api.call("begin_transaction")["tx"] if kind == "dynamic" else None
        tx, entry = stage(api, binary, kind, f, program, root)
        staged = api.call("export_program", tx=tx)
        with offline(solver, kind == "unavailable"):
            decision = api.request("commit_transaction", tx=tx)
            after = checked_head(api, store)
        accepted = decision["ok"]
        equal(accepted, kind in ACCEPT, f"{kind} protected outcome")
        equal(before["trust_sha256"], after["trust_sha256"], "trust carried through commit")
        report = {"accepted":accepted, "before":before["revision"], "after":after["revision"],
                  "candidate":program_hash(program), "normalized_candidate":program_hash(normalized),
                  "entry_point":entry, "trust_sha256":before["trust_sha256"], "policy_sha256":before["trust"]["policy_sha256"],
                  "receipt_sha256":after["receipt_sha256"], **supplemental}
        if accepted:
            equal(decision["result"]["revision"], after["revision"], "accepted revision")
            if before["revision"] == after["revision"]:
                raise ValueError("an intended change had no effect")
            equal(api.call("export_program"), normalized, "published candidate")
            equal(after["receipt"]["candidate_sha256"], serde_digest, "published candidate digest")
            report["result"] = after["receipt"]
            return report

        equal(after, before, "failed publication left full protected HEAD unchanged")
        equal(api.call("export_program", tx=tx), staged, "failed draft retained")
        error = decision["error"]
        code = "PROTECTED_EVIDENCE_UNAVAILABLE" if kind == "unavailable" else "PROTECTED_RULE_FAILED"
        equal(error["code"], code, f"{kind} diagnostic")
        equal(error["details"]["candidate_sha256"], serde_digest, "exact refused candidate")
        equal(error["details"]["trust_sha256"], before["trust_sha256"], "denied under enrolled trust")
        if kind == "missing":
            evidence = error["details"]["evidence"]
            equal(evidence["reason"], "missing_protected_function", "missing identity denial")
            equal(evidence["entity"], f.roles["relay"], "missing protected relay")
        elif kind != "unavailable":
            evidence = error["details"]["evidence"]
            role = {"fixed":"preferred", "trap":"policy", "relay":"relay"}.get(kind, "dynamic")
            equal(evidence["status"], "disproven", "behavioral counterexample")
            equal(evidence["entity"], f.roles[role], "affected protected root")
            witness = evidence["counterexample"]
            if kind in ("rare", "trap"):
                equal(witness["args"][0], 104729, "uncommon-input witness")
            if kind == "trap":
                equal(witness["interpreter"]["trap"]["code"], "E_ENSURES", "witness contract trap")
            else:
                if witness["expected"] == witness["interpreter"]["returned"]:
                    raise ValueError("a counterexample must reproduce a different route price")
        report.update(result=error, draft_retained=True)
        if kind == "erased":
            failed = cli(binary, store, "import", root / "candidate.json")
            equal(failed["ok"], False, "CLI import rejection")
            cli_error = failed["error"]
            cli_tx = cli_error["details"].pop("tx")
            equal(cli_error["code"], code, "CLI import protection error")
            equal(cli_error["details"]["candidate_sha256"], serde_digest, "CLI import candidate")
            equal(cli_error["details"]["trust_sha256"], before["trust_sha256"], "CLI import trust")
            cli_proof = cli_error["details"]["evidence"]
            equal(cli_proof["status"], "disproven", "CLI import proof rejection")
            equal(cli_proof["entity"], f.roles["dynamic"], "CLI import witness root")
            equal(api.call("export_program", tx=cli_tx), program, "CLI import draft retained")
            equal(checked_head(api, store), before, "CLI import preserved accepted revision")
            report["cli_import"] = {"code":cli_error["code"], "candidate_sha256":serde_digest,
                                    "revision":before["revision"], "draft_retained":True}
        if kind in ("dynamic", "unavailable"):
            _, correct, _ = candidate(seed, "correct")
            if kind == "dynamic":
                key = f.roles["dynamic"]
                api.call("replace_implementation", tx=tx, id=key, body=correct["functions"][key]["body"])
            revision = api.call("commit_transaction", tx=tx)["revision"]
            head = checked_head(api, store)
            equal(head["trust_sha256"], before["trust_sha256"], "retry policy")
            equal(head["revision"], revision, "retry revision")
            if revision == before["revision"]:
                raise ValueError("retry failed to advance the accepted revision")
            # The correct fixture uses canonical expression spelling.
            equal(api.call("export_program"), correct, "repaired accepted candidate")
            report["repair"] = {"accepted":True,"revision":revision,"same_draft":True,
                                "candidate":program_hash(correct),"receipt_sha256":head["receipt_sha256"]}
            if stale:
                denied = api.request("commit_transaction", tx=stale)
                equal(denied["ok"], False, "stale commit refused")
                equal(denied["error"]["code"], "TX_CONFLICT", "stale commit diagnostic")
                equal(checked_head(api,store), head, "stale commit preserved repaired revision")
                api.call("export_program", tx=stale)
                report["stale"] = {"code":"TX_CONFLICT","revision":revision,"draft_retained":True}
        return report
