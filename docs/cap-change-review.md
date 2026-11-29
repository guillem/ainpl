# Wholesale cap change review

A wholesale customer requesting a 95% discount should pay 20% of the list price. The original policy allowed a 100% discount and charged 5%. This change caps the **allowed discount** at 80%. Each wholesale route already subtracts that discount from 100. Negative requests still receive zero discount. Checkout retains its 100% discount cap and refunds retain 80%.

**Independent reviewer verdict — ACCEPT.** A fresh reviewer received a clean checkout at `a898d99eeb99aa62288cf6d1d05a649e133637c7` and this record. The reviewer regenerated both bases, inspected the exact production and test edits, confirmed all three reported callers, rebuilt both standalone Wasm modules and reproduced their digests. All four candidate grades, twelve controls and both exact-policy proofs reproduced. The reviewer needed no information from the implementing sessions. [Reviewed snapshot](https://github.com/guillem/ainpl/tree/a898d99eeb99aa62288cf6d1d05a649e133637c7)

The reviewer ran the following command after provisioning dependencies in that checkout. The rebuilt Rust debug executable had a different binary digest from the original trial executable. Both builds produced the same two Wasm artifacts and grades. The trace timestamps reproduce the gateway timing. Whole-session timing and model usage come from the archived session counters.

```sh
python3 -B benchmarks/cap_review/replay.py --controls --pyright ./target/cap-review-tools/node_modules/.bin/pyright --z3 ./target/cap-review-tools/bin/z3 --out ./target/independent-cap-review
```

The experiment began from toolchain commit `1396e3b710d987703d3fa5866fce5840964319c0`. The fixture and acceptance design were frozen at `de678751b7f68879daba49214e78809778b18b33`, and the grader and participant gateway at `1fcdce1388f6c175559509e21a8cfd192419e9d0`, before any implementer received a project. Each pair used the same generated call graph in AINPL and Python, six unrelated functions and three wholesale production callers. Each session could inspect diagnostics and add tests. The discovery pair received the business request without a target name. [Frozen design](../benchmarks/cap_review/design.md) · [Participant brief](../benchmarks/cap_review/participant.md) · [Fixture generator](../benchmarks/cap_review/fixture.py)

## Reproduce independently

From the repository root, build the Rust CLI and supply Pyright 1.1.408. Python 3.9+, Node.js and Rust 1.89+ are required. The npm prefix below installs the optional language server and CLI under the local build directory. A previously installed copy can be supplied through `--pyright`. After dependencies are available, replay needs neither network access nor a model.

```sh
cargo build --locked
npm install --prefix ./target/cap-review-tools --ignore-scripts --no-audit --no-fund --save-exact pyright@1.1.408
python3 -B benchmarks/cap_review/replay.py --controls --pyright ./target/cap-review-tools/node_modules/.bin/pyright
```

In a checkout preprovisioned with `target/debug/ainpl`, `target/debug/ainpl-smt` and the pinned Pyright package, start with the replay command. For the independent exact-policy proof, put a Z3 executable on PATH or pass its path; the offline review checkout provides it at `./target/cap-review-tools/bin/z3`. The command reconstructs both native revisions, checks the digest of each exported program, appends the exact business postcondition to an audit copy, and runs the existing signed bit-vector verifier. The submitted contracts remain available in the reconstruction.

```sh
python3 -B benchmarks/cap_review/replay.py --pyright ./target/cap-review-tools/node_modules/.bin/pyright --z3 ./target/cap-review-tools/bin/z3
```

To inspect the original code and examples independently, materialize a base in a new directory with `python3 -B benchmarks/cap_review/fixture.py --seed 211 --out /path/to/new/base`. Seed 307 reconstructs the discovery pair. Each submission record contains its exact changes from that base. Pass `--out /path/to/new/review` to retain the reconstructed stores, programs and Python source trees; for example `target/debug/ainpl --store /path/to/new/review/r1/store build /path/to/new/review/r1/policy.wasm` emits the standalone module. `--attempt r1` through `--attempt r4` selects a single replay. [Tool versions and binary digest](../benchmarks/cap_review/recorded/versions.json) · [Independent grader](../benchmarks/cap_review/grade.py)

## Change and evidence

All four submissions changed one production function, `pricing.discount_limit_harbor`. Both seeded graphs happened to assign this display name to wholesale; their AINPL IDs differ. Python changed the upper constant in `min(100, max(0, requested))` to 80. AINPL changed `let cap = 100` to `let cap = 80` in the existing clamp. The three production callers were `wholesale.wholesale_quote`, `partners.partner_allowance_001` and `partners.partner_allowance_002`. All four implementers reported the exact set. Pyright also found test references, which the agents correctly excluded.

| Attempt | Base → candidate (AINPL revision or Python source-tree digest) | Wholesale policy and direct callers |
| --- | --- | --- |
| Known AINPL, 211 | `d02d41cfb187` → `5337b25a8489` | `f5bb1899633` → callers `f102db4d558`, `fb87d310d3b`, `fa83b628efa` in the order named above. [Exact revisions and changes](../benchmarks/cap_review/recorded/r1/submission.json) |
| Known Python, 211 | `25852ad015ed` → `fea831b4bea5` | `pricing.py` contains the policy. `test_public.py` adds a boundary test including independent checkout and refund assertions. [Exact trees and source changes](../benchmarks/cap_review/recorded/r2/submission.json) |
| Discovery Python, 307 | `28486f3e0698` → `494b134ca8ac` | Same policy file. `test_public.py` adds a wholesale boundary test. [Exact trees and source changes](../benchmarks/cap_review/recorded/r3/submission.json) |
| Discovery AINPL, 307 | `0d2fcf947b00` → `e556165da83c` | `fce7e705a66` → callers `f94d1e18c04`, `ff5d19fa396`, `f3f8756b600` in the order named above. Both AINPL submissions add policy examples at 80 and 81, plus a public payable example at 95. [Exact revisions and changes](../benchmarks/cap_review/recorded/r4/submission.json) |

All original interfaces, postconditions and examples were retained. The independent oracle checked 24 inputs per function across 14 functions, including signed i32 limits, cap boundaries and nine seeded inputs. The two native candidates each matched **336/336 in the interpreter and 336/336 in standalone Wasm**. The two Python candidates each matched **336/336 in CPython**, passed Pyright 1.1.408 with zero diagnostics, passed the pristine eight-test suite against the submitted production files and passed all nine submitted tests. Both AINPL candidates passed all 19 stored examples. At a request of 95, wholesale, checkout and refund returned payable percentages **20, 5 and 20**. [Known AINPL grade](../benchmarks/cap_review/recorded/r1/grade.json) · [Known Python grade](../benchmarks/cap_review/recorded/r2/grade.json) · [Discovery Python grade](../benchmarks/cap_review/recorded/r3/grade.json) · [Discovery AINPL grade](../benchmarks/cap_review/recorded/r4/grade.json)

The independent native audit asked whether the submitted policy returns the **exact clamp** for every signed i32 request. Each policy has no entry preconditions. For both, Z3 5.4.1 reported a satisfiable entry query, an unsatisfiable violation query and `vacuous:false`. This proof covers the checked policy expression under the toolchain's bit-vector translation. The Wasm observations and Python execution are behavioral evidence on the enumerated cases. The original production contract alone would still admit a 100% discount. [Known proof](../benchmarks/cap_review/recorded/r1/exact-cap-proof.json) · [Discovery proof](../benchmarks/cap_review/recorded/r4/exact-cap-proof.json) · [Solver scope](smt.md)

The four unchanged controls failed wholesale behavior. The four wrong-policy controls left wholesale wrong and also regressed checkout. All four reference controls passed. The replay checks these reasons, candidate identities and the digest of all twelve reports. [Control results](../benchmarks/cap_review/recorded/controls.json)

The two standalone Wasm modules are each 1,166 bytes. Their SHA-256 digests are `d7dd26b83388d84e8bd572e7e23e0be498c0c24dd700787c67845ad7ca844dd1` (r1) and `e055c3a575c4e7b56e89911badc5bb894a111dcaa647c5b9507b58ce6a575ac8` (r4).

## Cost of the four attempts

Four fresh Codex sessions used `gpt-6.2-astra` with `ultra` reasoning, a separate editable directory per attempt and the same 28-operation/10-minute budget. Agents could use only their participant gateway by instruction. They shared the host filesystem. The frozen grader and other sessions' traces were outside their editable projects. All four submitted within budget. All received an initial draft or ordinary Python source, followed the same public brief and saw no held-out grading feedback before finishing.

| Order and condition | Grade | Calls including finish | Gateway / whole session seconds | Actual input (cached subset) | Actual output |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 · Known AINPL | Pass | 20 | 47.8 / 58.1 | 301,086 (288,000) | 1,086 |
| 2 · Known Python + Pyright | Pass | 16 | 34.4 / 44.2 | 278,874 (254,336) | 1,056 |
| 3 · Discovery Python + Pyright | Pass | 17 | 52.4 / 62.3 | 459,251 (445,568) | 1,127 |
| 4 · Discovery AINPL | Pass | 24 | 72.7 / 83.2 | 641,256 (633,344) | 1,369 |

The inputs are the native session's provider-reported totals across model turns, including replayed context and cached input. Reasoning tokens are included in output. For example, discovery AINPL had **7,912 uncached input tokens**, compared with **13,683** for discovery Python. Gateway time runs from the first request to the final reply. Whole-session time includes startup, reasoning and the final response. This study collected no scripted wire-token estimate or monetary charge. [Known native counters](../benchmarks/cap_review/recorded/r1/observation.json) · [Known Python counters](../benchmarks/cap_review/recorded/r2/observation.json) · [Discovery Python counters](../benchmarks/cap_review/recorded/r3/observation.json) · [Discovery native counters](../benchmarks/cap_review/recorded/r4/observation.json)

| Calls by stage | Help + finish | Navigation and reads | Production edit | Test edits | Validation, execution and diff |
| --- | ---: | ---: | ---: | ---: | ---: |
| Known AINPL | 2 | 8 | 1 | 3 | 6 |
| Known Python | 2 | 9 | 1 | 1 | 3 |
| Discovery Python | 2 | 8 | 1 | 1 | 5 |
| Discovery AINPL | 2 | 8 | 1 | 3 | 10 |

Every attempt made one production edit with **zero corrective implementation edits**. Both Python sessions deliberately wrote a regression test first, observed it fail on the old policy, and passed it after the change. In discovery, the two arms spent eight calls each on navigation. The seven extra native calls comprised five extra checks and two extra test-edit operations. The native agent sampled behavior before and after editing, compiled Wasm and asked for verification; Python could express several assertions in one file edit. Pyright navigation starts a language server for each gateway navigation request. Differences in check selection, tool granularity, cache hits and startup limit any inference about typical cost. No guided follow-up was needed. [Known native trace](../benchmarks/cap_review/recorded/r1/actions.jsonl) · [Known Python trace](../benchmarks/cap_review/recorded/r2/actions.jsonl) · [Discovery Python trace](../benchmarks/cap_review/recorded/r3/actions.jsonl) · [Discovery native trace](../benchmarks/cap_review/recorded/r4/actions.jsonl)

The archived traces retain each metered request, reply, error and timing. The published copies replace the absolute trial project directory in test tracebacks with `<project>`. Each observation records the original and published trace hashes. The reviewable change can be reconstructed without access to a private chat or a live model.
