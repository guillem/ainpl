"""Drive both enrolled publishers via their public commands; audit the accepted objects."""
import base64

from approval_cases import DELTA, digest, load, require, save
from cap_review.fixture import python_tree_hash, read_tree
from protected_tier.native_trials import Session, cli, object_at, result, snapshot
from protected_tier.python_trials import call as python_cli


class Arm:
    def __init__(self, name, root, binary, solver, authority, store=None):
        self.name, self.root, self.binary = name, root, binary
        self.solver, self.authority = solver, authority
        self.store = store or root / (name + "-store")

    def files(self, which):
        return self.root / "candidates" / which

    def rule(self, era):
        return self.root / "rules" / (self.name + "-" + era + ".json")

    def api(self, op, **fields):
        with Session(self.binary, self.store) as api:
            return api.request(op, **fields)

    def enroll(self):
        old = self.files("old")
        if self.name == "ainpl":
            result(cli(self.binary, self.store, "init"))
            result(cli(self.binary, self.store, "import", old / "program.json"))
            result(cli(self.binary, self.store, "protect-tier", self.rule("old"), self.solver, self.authority))
        else:
            response = python_cli("init", self.store, sources=old / "sources", z3=self.solver,
                                  policy=self.rule("old"), authority=self.authority)
            require(response["ok"], str(response))
        return self.inspect()

    def inspect(self, revision=None):
        selection = {"revision": revision} if revision else {}
        if self.name == "ainpl":
            meta = result(self.api("get_protection", **selection))
            rev = meta["revision"]
            if not revision:
                require(result(self.api("head"))["revision"] == rev, "get_protection differs from HEAD")
            program, candidate, manifest = snapshot(self.store, rev)
            require(program == result(self.api("export_program", revision=rev)), "export differs from stored records")
            for key in ("receipt", "trust"):
                sha = meta[key + "_sha256"]
                require(manifest["protection"][key + "_sha256"] == sha and
                        object_at(self.store, "protection", sha) == meta[key], "invalid " + key + " chain")
            receipt, trust = meta["receipt"], meta["trust"]
            rule = trust["policy"]
            rule_id = trust["policy_sha256"]
            require(receipt["candidate_sha256"] == candidate and receipt["policy_sha256"] == rule_id and
                    receipt["trust_sha256"] == meta["trust_sha256"], "wrong receipt binding")
            proofs = receipt["evidence"]["roots"]
            require(receipt["evidence"]["status"] == "proven" and
                    {p["entity"] for p in proofs if p["violation_query"] == "unsat"} ==
                    {rule[r] for r in ("policy", "preferred", "standard", "dynamic", "relay")} and len(proofs) == 5,
                    "missing a proven AINPL subject")
            gov = receipt["governance"]
            return {"revision": rev, "parent": manifest["parent"], "candidate": candidate, "rule": rule,
                    "rule_id": rule_id, "state": gov["state"], "receipt_id": meta["receipt_sha256"],
                    "authority": trust["authority"], "transition": meta.get("transition"), "raw": meta}
        meta = python_cli("head", self.store, **selection)
        require(meta["ok"], str(meta))
        rev, receipt = meta["revision"], meta["receipt"]
        require(digest(receipt) == rev and object_at(self.store, "revisions", rev) == receipt,
                "invalid Python accepted receipt")
        files = self.tree(meta["candidate"])
        require(python_tree_hash(files) == meta["candidate"] == receipt["candidate"], "incorrect Python tree binding")
        gov = receipt["governance"]
        rule = gov["policy"]
        require(digest(rule) == receipt["policy_sha256"] == meta["policy_sha256"], "incorrect Python rule binding")
        proofs = receipt["proofs"]
        roles = {"policy", "standard", "preferred", "dynamic", "relay"}
        require(set(proofs) == roles and all(proofs[r]["symbol"] == rule[r] and
                proofs[r]["violation_query"] == "unsat" for r in roles), "missing a proven Python subject")
        return {"revision": rev, "parent": receipt["parent"], "candidate": meta["candidate"], "rule": rule,
                "rule_id": meta["policy_sha256"], "state": gov["base_state"], "receipt_id": rev,
                "authority": gov["authority"], "transition": gov["transition"], "raw": meta}

    def tree(self, candidate):
        stored = load(self.store / "trees" / (candidate + ".json"))
        return {name: base64.b64decode(data, validate=True) for name, data in stored.items()}

    def stage(self, which):
        root = self.files(which)
        if self.name == "python":
            return {"sources": root / "sources", "base": self.inspect()["revision"]}
        tx = result(self.api("begin_transaction"))["tx"]
        result(self.api("import_program", tx=tx, program=load(root / "program.json")))
        return {"tx": tx}

    def staged(self, token):
        if self.name == "ainpl":
            return result(self.api("export_program", **token))
        return python_tree_hash(read_tree(token["sources"]))

    def ordinary(self, token):
        if self.name == "ainpl":
            return self.api("commit_transaction", **token)
        return python_cli("publish", self.store, **token)

    def ordinary_rule(self, token):
        if self.name == "ainpl":
            authored = {**self.staged(token), "protection": load(self.rule("new"))}
            return self.api("import_program", program=authored, **token)
        return python_cli("publish", self.store, policy=self.rule("new"), **token)

    def propose(self, token):
        if self.name == "ainpl":
            proposal = result(self.api("propose_tier_change", **token))
            obj, proposal_id = proposal["proposal"], proposal["proposal_id"]
        else:
            reply = python_cli("propose", self.store, **token, policy=self.rule("new"))
            require(reply["ok"], str(reply))
            obj, proposal_id = reply["proposal"], reply["proposal_sha256"]
        require(obj["delta"] == DELTA and obj["arm"] == self.name and digest(obj) == proposal_id, "invalid proposal")
        return obj

    def apply(self, token, proposal, decision):
        if self.name == "ainpl":
            return self.api("apply_tier_change", **token, proposal=proposal, decision=decision)
        path = self.root / "submissions" / self.name
        save(path / "proposal.json", proposal)
        save(path / "decision.json", decision)
        return python_cli("apply", self.store, **token, proposal=path / "proposal.json", decision=path / "decision.json")


def brief(head):
    return {key: head[key] for key in ("revision", "rule_id", "state", "receipt_id", "candidate")}
