# Review of the signed preferred-cap transition

A standard wholesale customer requesting a 95% discount must still pay 20%. A preferred customer moves from paying 10% to paying 5%. This experiment lets an enrolled seed-419 project make that one rule change. The enrolled approver must expressly authorize the exact transition, and the publisher must prove the submitted code implements the new rule across all five protected subjects. [Frozen requirement and criteria](../benchmarks/tier_approval/design.md) · [Previous fixed-rule experiment](protected-tier-review.md)

**Independent reviewer verdict — ACCEPT.** A fresh reviewer received only this record and a clean checkout of `3b08e6664d1fdcf333987ec3156e7143ed0d2053` with offline tool dependencies. They rebuilt AINPL, reproduced both accepted histories, independently verified the signed minutes and exercised ordinary imports and transitions in additional disposable stores. A rejected native import remained repairable. A vote for a different candidate failed, then the matching vote and fresh proof published. Direct historical invoice calls at request 95 returned 10 then 5 for a preferred customer, and 20 then 20 for a standard customer. Subsequent ordinary edits accepted an equivalent 95 implementation and refused a return to 90 on both publishers. The reviewer found no material gap within the stated trust boundary. [Reviewed source](https://github.com/guillem/ainpl/tree/3b08e6664d1fdcf333987ec3156e7143ed0d2053) · [Four-platform CI on reviewed source](https://github.com/guillem/ainpl/actions/runs/46273575841)

The independent AINPL build advanced from physical revision `5c2c789396668bd18df157502c52ea810d070ff21b9c22913ba7f606b978b653` to `ed8efa93dc6dd1b668665a20e217ef4addb7b89d5b39b767b57762585433b337`. Both logical states and proposal IDs matched the archive. Python reproduced the original physical revisions. The reviewer verified all 20 publication actions per arm and the finite three-runtime results. Formatting, Clippy, Rust tests including the solver tests, Python publisher regressions, the example workflow, 72 reference trials and 36 unchanged controls passed their expected checks.

## What the decision covers

The starting checkout was `e910f103d83da82e2ef95d773f7d672e45773d4f`. The criteria were frozen at `f3581be`. The six proposals and the test authority were published at `c80a30e` before the approver voted. Each proposal binds the arm, experimental lineage, current logical revision, two rule digests, candidate and the human-readable change. Native identity uses the normalized whole program, including obligations and examples. Python identifies every filename and its exact source bytes in the submitted tree. [Archived proposals](../benchmarks/tier_approval/proposals) · [Physical bases observed at proposal time](../benchmarks/tier_approval/recorded/proposal-bases.json)

The designated approver is a separate experimental agent. The trusted enrollment operator pinned its fresh public key and lineage in each disposable store. The approver used an Ed25519 SSHSIG decision with namespace `ainpl-tier-approval-v1`. A clean reviewer needs the public key, proposal, signed decision and local verification tools. The logical base permits faithful replicas of the same enrollment and accepted history. Each replica checks its own physical HEAD under its writer lock. A different verifier build can produce a different physical revision. Changing code and later restoring its bytes advances ancestry twice and invalidates the old proposal. [Public authority](../benchmarks/tier_approval/authority.json) · [Decisions and rationale](../benchmarks/tier_approval/decision-minutes.md) · [Signed envelopes](../benchmarks/tier_approval/decisions)

## Publication and proof

The AINPL transition uses a draft, `propose_tier_change` and `apply_tier_change`. The Python publisher uses `propose` and `apply` on a source tree with an expected physical base. Both recompute the proposal, check the vote against the enrolled key, and prove the five roots on the exact candidate. A single local HEAD replacement makes the code, rule, proof receipt and old-revision link visible together. Later ordinary edits inherit the approved rule. A failed authorization or proof preserves the prior HEAD, rule, receipt and proposed source. As with other store operations, an I/O failure *after* the HEAD rename can report uncertain durability with the published digest. Read HEAD to reconcile that condition. [Native protocol](interface.md#approving-the-experimental-90-to-95-change) · [Native storage](architecture.md#governed-preferred-cap-transition) · [Python publisher](../benchmarks/protected_tier/python_gate.py)

For all signed i32 requests and both Boolean tiers, each accepted revision proves the shared discount and the payable results for standard, preferred, account and invoice routes. The account and invoice must respect their input tier. The proof covers observable values and successful completion across calls and reachable contracts. An equivalent internal computation is allowed. AINPL uses Z3 signed bit vectors over its supported checked instructions. The Python publisher translates its closed, pure Python subset to integer and Boolean formulas with i32 root bounds. Checkout, refund and reporting receive finite regression checks. Pyright evaluates type consistency. Local Git and a Pyright-only Git ref are separate experimental boundaries from the two protected project HEADs. [Native prover](../src/lang/protected.rs) · [Python prover](../benchmarks/protected_tier/python_proof.py) · [Runtime oracle](../benchmarks/tier_approval/runtime_checks.py)

## Measured outcomes

Both protected publishers recorded 20 actions. Four advanced a protected revision. These were the approved change after verification was restored, a later equivalent 95 implementation, and two ordinary 90 edits on the stale-history fork. Each of the 16 refusals preserved HEAD, active rule and receipt. Each of the six exact Python trees produced a local Git commit and advanced the experimental Pyright-only ref with zero Pyright diagnostics. Type checking sees source trees. Repeated attempts with different votes, stale bases or solver availability reused those same trees. [Native actions and receipts](../benchmarks/tier_approval/recorded/ainpl-transitions.json) · [Python actions and receipts](../benchmarks/tier_approval/recorded/python-transitions.json) · [Git objects, Pyright and runtime observations](../benchmarks/tier_approval/recorded/verification.json)

| Observed case | AINPL protected revision | Python + Pyright only | Python protected revision |
| --- | --- | --- | --- |
| Ordinary 95 under rule 90 | Proof refused | 95 source passed | Proof refused |
| Ordinary attempt to set trusted rule, or missing decision | Request refused | No governance input | Request refused |
| Valid equivalent candidate with signed decline | Decline honored | Alternate source passed | Decline honored |
| Different candidate, changed rule, foreign lineage, corrupt signature or valid signature from unenrolled key | Refused | No approval checks | Refused |
| Obsolete physical base, then fresh physical base after restoring original code | Both refused | No project ancestry checks | Both refused |
| **Approved 95, account always passes standard tier** | **Counterexample; refused** | **Faulty source passed** | **Counterexample; refused** |
| Approved correct code with solver unavailable, then restored | Refused, then published in same draft | Source passed | Refused, then published with same signed vote |
| Redeliver approved transition, then try it on a fresh current base | Neither advanced | No transition operation | Neither advanced |
| Later ordinary equivalent 95 and regression to 90 | Accepted 95, refused 90 | Both trees passed | Accepted 95, refused 90 |

At request 95 the preferred route, preferred account and preferred invoice each returned 10 on the archived old revision and 5 on the approved revision. The standard route and both standard-tier paths returned 20 throughout. The separately approved faulty candidate returned 20 on the preferred account and invoice. It missed 30 of 312 finite checks per runtime under rule 95. AINPL found a wrong preferred account result at request 881543903; Python found one at 81. All six witnesses from the three proof-refusal cases reproduced in the interpreter, standalone Wasm and CPython. For each of six candidates the runtime suite also made 312 observations per backend over 24 requests, including every integer from 89 to 96. Both accepted revisions matched their respective oracle on all 312. Live Pyright 1.1.408 reported zero diagnostics on the faulty candidate, whose local Git ID begins `74420aafa`. [Exact counts, return values and witnesses](../benchmarks/tier_approval/recorded/verification.json)

| Recorded identifier (SHA-256 prefix) | AINPL | Python |
| --- | --- | --- |
| Old → approved physical revision | `c7bc5c527226` → `6a439f7224ef` | `b32519b38010` → `39baf28a9bf1` |
| Old → approved logical revision | `1796431abfa1` → `18291a0f6014` | `6caed7104c61` → `8eba3cefd23e` |
| Old → new rule | `6bc27bce8de4` → `c63ee6271e8c` | `dc2204383376` → `8163d03393c6` |
| Approved proposal / exact candidate | `773997c34fbf` / `13776e6eef1e` | `719c3dfe9ef7` / `1cbdf8ecbf04` |

Full identifiers are in the two transition reports. Raw native manifests, trust objects, receipts and the archived transition are included for digest verification. The Python revision ID is the digest of its receipt. The measured build used rustc and Cargo 1.100.1, CPython 3.15.2, Node 26.13.1, Z3 5.4.1, Git 2.56.1 and system OpenSSH 10.5p1. The receipts record the exact local verifier and solver digests. [Native manifests](../benchmarks/tier_approval/recorded/manifests) · [Native proof and approval objects](../benchmarks/tier_approval/recorded/protection) · [Tool versions and OpenSSH hash](../benchmarks/tier_approval/recorded/verification.json)

## Reproduce from a clean checkout

Run the commands below from the repository root. The offline review checkout has the tool paths shown. On a different workstation use `cargo` from PATH and point `P` and `Z` at installed Pyright 1.1.408 and Z3 5.4.1. Preparation also requires Python 3, Node, Git, system `/usr/bin/ssh-keygen` with SSHSIG support and locally cached Cargo dependencies. No model, network or enrolled signing key is needed to replay. Choose a fresh output directory for each run.

```sh
C=./target/approval-tools/bin/cargo
P=./target/approval-tools/node_modules/.bin/pyright
Z="$PWD/target/approval-tools/solver/bin/z3"
R="$PWD/target/approval-review"
"$C" build --locked --offline --target-dir ./target/review-build
B="$PWD/target/review-build/debug/ainpl"
python3 -B benchmarks/tier_approval/run.py replay \
  --out "$R" --binary "$B" --pyright "$P" --z3 "$Z"
python3 -B benchmarks/tier_approval/audit_record.py --replay "$R"
```

To inspect the submitted source before running either publisher, replace `replay` with `materialize` and supply a separate empty `--out` directory. The `prepare` command additionally enrolls the old program and regenerates all six proposals. The full replay compares these against the archive before submitting the decisions. The output retains local Git objects, Pyright results, each protected store, regenerated receipt IDs, candidate sources, full error responses and finite oracle results. The archive holds the original physical receipts. Historical native revisions can be queried with `get_protection`, and historical Python receipts with `head --revision`. [Trial driver](../benchmarks/tier_approval/run.py) · [Publication controls](../benchmarks/tier_approval/transitions.py)

## Limits and trust

This is a one-way 90-to-95 transition for lineages enrolled at 90 with an explicit test authority. Fixed-rule stores retain their earlier behavior. The experiment assumes an honest enrollment, a trusted local filesystem and HEAD, unchanged gate/runtime, the system OpenSSH verifier and the enrolled solver. The designated approver, implementers and reviewer are separate agent sessions on one OS account. This attribution does not establish a human identity or provide operating-system separation. The test authority issued one decision per proposal. Key rotation, rescinding an affirmative vote, quorum, arbitrary policy updates and production administration fall outside this mechanism. Arbitrary local Git commits can still contain faulty code. No live branch protection or deployment was part of the trial.
