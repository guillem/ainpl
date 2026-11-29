# Wholesale preferred-tier signature migration

A wholesale request of 95% should leave a standard customer paying 20% of list price and a preferred customer paying 10%. To make the decision explicit at every call site, the shared policy changed from `(requested: int) -> int` to `(requested: int, preferred: bool) -> int`. Both parameters are required. Negative requests still receive no discount. Checkout and refund retain their own policies.

**Independent reviewer verdict — ACCEPT.** A fresh reviewer used only this record and a clean checkout at `f9683b588bac7c0de42bd5e6e45fb7719ee8f311`. They reconstructed all four candidates, ran the controls and exact-policy proofs twice with separate builds, and confirmed both Python caller graphs through the live Pyright language server. Each native module rebuilt to its recorded 944 bytes and SHA-256 digest and passed another 128 cross-route probes devised by the reviewer. They also reproduced all four submissions, twelve controls and two proofs from the earlier cap-change experiment. The handoff required no additional facts. [Reviewed snapshot](https://github.com/guillem/ainpl/tree/f9683b588bac7c0de42bd5e6e45fb7719ee8f311)

The reviewer ran the full replay below with the supplied binaries, then repeated it against a fresh offline Cargo build with `--binary target/reviewer-build/debug/ainpl`. Caller behavior has finite test coverage. The exact-policy proofs cover the policy body across its full input domain. Model usage and whole-session timing are archived provider measurements.

## Reproduce from a clean checkout

The Rust toolchain source and original cap-change record are at `e32f4f947f8154bb5ad5e2f1169bdeb167401e92`. The protocol was committed at `ecde5f9`. Both fixture seeds, the independent oracle, the gateway and all sixteen control outcomes were committed at `2dee7e25841dfa306c6f153a5349eb4dbf5fa91a` before the first implementer session. The archive contains the exact changes from each base, including test changes. Regrading needs no model. [Protocol](../benchmarks/tier_review/design.md) · [Participant brief](../benchmarks/tier_review/participant.md) · [Original cap review](cap-change-review.md)

Use Python 3.9+, Rust 1.89+, Node.js and Pyright 1.1.408. To run the exact-policy proofs, supply Z3. The recorded run used Z3 5.4.1. The second command installs Pyright under the build directory. A preprovisioned checkout already has both Rust executables, Pyright at the path below, and Z3 at `./target/tier-review-tools/bin/z3`. A separate installation can supply its binary path to `--z3`. [Recorded tool versions](../benchmarks/tier_review/recorded/versions.json)

```sh
cargo build --locked
npm install --prefix ./target/tier-review-tools --ignore-scripts --no-audit --no-fund --save-exact pyright@1.1.408
python3 -B benchmarks/tier_review/replay.py --controls \
  --pyright ./target/tier-review-tools/node_modules/.bin/pyright \
  --z3 ./target/tier-review-tools/bin/z3 --out ./target/tier-review-replay
```

Use a fresh `--out` directory for each run, or omit it for temporary storage. Each native result contains a store and `program.json`. Each Python result contains its complete `sources/` tree. The replay reconstructs candidate identities, compares the fresh behavioral and static grades to the saved originals, checks the recorded gateway events, and reruns the controls. Omit `--z3` to run everything except the solver. Generate the original projects for an independent diff with the following commands. [Fixture generator](../benchmarks/tier_review/fixture.py) · [Oracle and runtime drivers](../benchmarks/tier_review/grade.py) · [Scope checks](../benchmarks/tier_review/scope.py)

```sh
python3 -B benchmarks/tier_review/fixture.py --seed 419 --out ./target/tier-base-419
python3 -B benchmarks/tier_review/fixture.py --seed 683 --out ./target/tier-base-683
```

## Production scope

| Function | Required change | Seed 419 native ID | Seed 683 native ID |
| --- | --- | --- | --- |
| Shared policy in `pricing` | Add Boolean parameter, retain identity. Seed 419 uses `discount_limit_ridge` and seed 683 uses `discount_limit_harbor`. | `f56c2fc8b0e` | `f24b9c73c4c` |
| `wholesale.standard_order_quote` | Direct caller supplies false | `ff37a14fcfe` | `f246f9f9abb` |
| `partners.preferred_order_quote` | Direct caller supplies true | `f98eb40509e` | `f72477e8210` |
| `accounts.wholesale_account_quote` | Direct caller forwards the customer's existing flag | `f2f93a24855` | `fb6d8413e88` |
| `invoices.wholesale_invoice_quote` | Transitive dependent, keeps forwarding both arguments to the account route | `f7ed3472d84` | `f96fb51dba4` |

The original policy examples at −4, 80 and 95 carry forward as standard-tier cases, with expected discounts of 0, 80 and 80. All public route signatures and the checkout, refund and reporting modules are compared with their original definitions. The oracle evaluates 28 signed requests, including both signed i32 limits, 79/80/81, 89/90/91, 95 and nine additional seeded requests. Across ten functions and both tiers where applicable this gives 364 expected results per runtime.

## What the controls caught

Each control ran on both seeds in both languages. [All sixteen checker reports](../benchmarks/tier_review/recorded/controls.json)

| Control | Static and public checks | Independent behavior |
| --- | --- | --- |
| Original one-argument policy | AINPL validation and Pyright accept the original program. The Python suite explicitly adapted for the new signature fails. | The signature audit rejects the old interface. At 95 the preferred route charges 20%. A direct two-argument probe errors in CPython and the AINPL interpreter. JavaScript calling the old one-argument Wasm export ignores the surplus argument and returns 80. |
| Preferred caller omits the flag | AINPL reports `E_ARITY` on that caller at `body@6` (expected 2, actual 1). The grader retains the invalid native snapshot as a draft. Pyright reports `reportCallIssue` at line 5 in `partners.py`, identifying missing parameter `preferred`. Python public tests fail. | Native execution is gated by static validation. CPython raises `TypeError` on the preferred route for all 28 requests. Its other 336 cases pass. |
| Dynamic caller hard-codes false | Native validation, all 24 stored examples, Pyright and the Python public tests pass. | Preferred account and invoice routes charge 20% at 95. The oracle catches 26 mismatches on seed 419 and 28 on seed 683 in every applicable runtime. The fixed preferred-order route still charges 10%. |
| Complete reference migration | Static checks and original adapted examples pass in both languages. | All 364 results match per runtime on each seed. |

The replay also asks Z3 to prove the policy on the two native wrong-tier controls. Both policies satisfy the exact two-tier formula over all signed i32 inputs and either Boolean value. Both migrations still fail, because an otherwise correct policy receives the wrong flag. The audit augments a copy with the exact postcondition and checks unrestricted entry; it trusts the AINPL translation and Z3. Caller correctness is assessed separately by inspecting call sites and exercising each route.

## How effort was measured

Four fresh Codex sessions ran serially with `gpt-6.2-astra` at `ultra` reasoning, a ten-minute gateway limit and 40 gateway operations plus submission. The known pair received only the additional policy handle. Each blind session had to discover it from the business request and its project. Isolation was cooperative on a shared host. Agents had separate workspaces and could access only the participant gateway by instruction. The oracle, original snapshots and other sessions' transcripts were outside those workspaces.

Gateway counts include help, submission and failed requests. An atomic native batch is one request. Its constituent edit count is reported alongside the trace. Pyright navigation uses real language-server workspace-symbol and call-hierarchy requests. Gateway time spans first request to final reply. Whole-session time and model tokens are the provider's recorded counters. Input includes reused and cached context, output includes reasoning. The archived request and reply byte counts measure normalized gateway payloads separately. No monetary cost or harness token estimate was inferred.

## Submitted candidates

| Order and condition | Native revision or Python tree, base → candidate | Submitted checks | Evidence |
| --- | --- | --- | --- |
| 1 · Known AINPL | `d040d516c92e` → `b6b79f7bd1d2` | 364/364 interpreter and 364/364 Wasm, 29 examples | [Exact candidate](../benchmarks/tier_review/recorded/r1/submission.json) · [Grade](../benchmarks/tier_review/recorded/r1/grade.json) · [Trace](../benchmarks/tier_review/recorded/r1/actions.jsonl) · [Counters](../benchmarks/tier_review/recorded/r1/observation.json) · [Proof](../benchmarks/tier_review/recorded/r1/proof.json) |
| 2 · Known Python + Pyright | `771bea60895b` → `d597e2f28e2e` | 364/364 CPython, 12 tests, Pyright clean | [Exact candidate](../benchmarks/tier_review/recorded/r2/submission.json) · [Grade](../benchmarks/tier_review/recorded/r2/grade.json) · [Trace](../benchmarks/tier_review/recorded/r2/actions.jsonl) · [Counters](../benchmarks/tier_review/recorded/r2/observation.json) |
| 3 · Blind Python + Pyright | `664ba7b6b25a` → `5df74307ce6d` | 364/364 CPython, 10 tests, Pyright clean | [Exact candidate](../benchmarks/tier_review/recorded/r3/submission.json) · [Grade](../benchmarks/tier_review/recorded/r3/grade.json) · [Trace](../benchmarks/tier_review/recorded/r3/actions.jsonl) · [Counters](../benchmarks/tier_review/recorded/r3/observation.json) |
| 4 · Blind AINPL | `52513e5baa6a` → `bf4a33ccbe7f` | 364/364 interpreter and 364/364 Wasm, 29 examples | [Exact candidate](../benchmarks/tier_review/recorded/r4/submission.json) · [Grade](../benchmarks/tier_review/recorded/r4/grade.json) · [Trace](../benchmarks/tier_review/recorded/r4/actions.jsonl) · [Counters](../benchmarks/tier_review/recorded/r4/observation.json) · [Proof](../benchmarks/tier_review/recorded/r4/proof.json) |

The candidate links contain the complete identities, changed function records or exact replacement source files and the submitting agent’s two caller lists. Native grades also contain the size and SHA-256 digest of the compiled standalone module. Each Python grade includes a second run of the independently adapted original ten-test suite.

## Observed effort and repair

| Attempt | Calls | Setup + submit | Navigation | Edits | Checks | Gateway / whole time (s) | Input (cached subset) | Output | Gateway bytes, request / reply |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Known AINPL | 18 | 2 | 8 | 2 | 6 | 42.3 / 56.4 | 238,273 (209,536) | 1,223 | 2,329 / 8,599 |
| Known Python + Pyright | 22 | 2 | 12 | 5 | 3 | 55.1 / 63.9 | 343,954 (336,640) | 1,498 | 3,185 / 10,340 |
| Blind Python + Pyright | 28 | 2 | 14 | 9 | 3 | 65.2 / 77.3 | 456,572 (447,104) | 1,446 | 3,908 / 11,633 |
| Blind AINPL | 16 | 2 | 8 | 1 | 5 | 37.5 / 49.9 | 234,627 (222,464) | 1,357 | 2,334 / 8,174 |

- **Known AINPL** changed the signature, validated the partial draft and received three `E_ARITY` errors naming the direct callers. One eight-edit batch completed the policy, adapted its examples, repaired the callers and added tests. The next validation passed.
- **Known Python** and **blind Python** each observed six Pyright errors after editing the policy. Three identified production callers and three identified old policy examples. Each had one diagnostic-to-repair round and then passed diagnostics and tests. Known Python put the test changes into one edit and added two test methods. Blind Python made five test edits, extending existing methods with new assertions.
- **Blind AINPL** found a wholesale route, followed it to the shared policy and queried direct and transitive callers. It made a single nine-edit atomic batch. Its first validation passed. The missed-caller controls preserve the diagnostic for a partial edit on this seed.
- Every attempt reported the correct three direct callers and one indirect dependent, retained the original obligations, and submitted within budget without assistance. Each native submission added five stored examples. The optional Z3 audit proved the exact policy for both candidates, with satisfiable entry, unsatisfiable violation and no vacuity. All run reports independently checked standard and preferred amounts on the dynamic caller and its relay.

Blind Python used twelve more gateway calls than blind AINPL. There were six more navigation requests and eight more edit requests in Python, while AINPL performed two more validation or execution requests. The Python agent made four production edits and five test edits. The native agent combined nine constituent edits into a single request. The known pair's four-call difference likewise includes the native agent's eight-edit batch. One session per condition, different tool granularity and cache reuse limit the comparison. For example, blind AINPL used 12,163 uncached input tokens and blind Python used 9,468. No per-language cost or reliability estimate follows from these four observations.
