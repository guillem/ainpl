# A protected preferred-tier rule at publication

An enrolled project must charge 20% of list price on a standard 95% wholesale discount request and 10% on a preferred one. That decision now reaches the **normal AINPL commit**. The earlier type-correct account caller that always chose the standard tier failed publication on both fixture seeds, even when a full program import also removed its editable assertion and examples. The equivalent Python protected publisher refused the same programs. All of them passed Pyright.

**Independent source-review verdict — ACCEPT.** A fresh reviewer rebuilt `80375b49a5639977ead732e0e1140bdce1416238` offline. Formatting, Clippy, all 50 Rust tests including the solver tests, seven Python regression groups and all 22 comparison cases passed. The reviewer checked the manifest and receipt hashes, executable pins, five unsatisfiable violation queries and their call dependencies. They reproduced 26,598 finite observations across the three runtimes. An earlier clean-checkout reviewer also accepted the gate using the supplied executable. [Source-reviewed snapshot](https://github.com/guillem/ainpl/tree/80375b49a5639977ead732e0e1140bdce1416238)

In a separate ordinary seed-419 CLI import, the rebuilt native gate returned `PROTECTED_RULE_FAILED` with a recoverable draft. At `(86, true)` the faulty account charged 20 where 14 was required. HEAD stayed `1913ce7fdeb8` and the subsequent correct import advanced it to `387c98335f30`. Python rejected the same source rule violation at `(81, true)`, retained `ca9f1c44cccf`, then published the correct source at `9551f19e0b89`. The second review found no material gap within the trust boundary below.

## Guarantee and trust boundary

The administrator enrolls five identities on a conforming HEAD. For signed i32 request `x` and Boolean `p`, the accepted discount is `max(0, min(x, 90 if p else 80))`. The shared policy must return that amount. The standard, preferred, account and invoice routes must return 100 minus the applicable discount. Standard and preferred orders have fixed tiers. Account and invoice use the incoming flag. Negative requests receive zero discount. Every protected invocation must return normally, including when a call or contract invokes another function. This guarantee concerns observable results and successful execution. Intermediate argument values may differ wherever the public outcome remains identical.

| | AINPL protected store | Python protected publisher |
| --- | --- | --- |
| Trusted subjects | Five original logical function IDs, module IDs, names and public signatures. A format-4 revision anchors its trust and receipt digests outside the editable program. | Five required qualified symbols and signatures in an externally enrolled closed module set. A history-linked revision binds the immutable source tree, policy and verifier. |
| Evidence for each commit | Symbolically execute the same checked instructions used by the backends across reachable calls. Prove that a wrong result or activated pre/postcondition failure is unsatisfiable using signed 32-bit bit vectors. The per-root ceiling is 4,096 expanded instructions, below interpreter fuel. | Translate the restricted CPython AST independently to unbounded integer and Boolean formulas with signed i32 root inputs. All production functions are checked for supported pure semantics. Prove the five roots, including reached assertions and short-circuit paths. |
| Authority | The trusted operator runs the one-time `protect-tier` CLI. Ordinary JSONL edits, projections, full imports, no-ops and commits inherit the rule. | The trusted operator runs `python_gate.py init`. Only `python_gate.py publish` advances the accepted project HEAD. It checks the caller's expected base before publication. |
| Receipt | The manifest binds the normalized candidate, enrollment trust, verifier and solver digests and five unsatisfiable violation queries with their dependency sets. | Each successful revision binds its parent, source identity, policy digest, checker, interpreter and solver identities, and five query digests with their dependency sets. |

Both gates re-prove the exact candidate on every ordinary commit. A missing subject, unsupported fragment, unavailable verifier or solver, deadline or inconclusive solver answer cannot authorize publication.

The native verifier and solver executables are content-pinned. Python pins its checker sources, interpreter executable and solver. The trust boundary includes the gate and runtime, trusted filesystem/HEAD, solver, ordinary builtins and import machinery. Python's guarantee assumes an unmodified production module environment and inputs of exact built-in `int` and `bool` types. A new policy or tool pin requires separate administrator authorization and enrollment of a new lineage. A plain export imported into a different open store has the destination's policy. Direct filesystem replacement, host mutation, arbitrary Git refs, merging and deployment sit outside either project boundary. Checkout, refund and reporting received regression checks outside the five proof obligations. [Native store format](architecture.md) · [Enrollment and protocol](interface.md) · [Python checker](../benchmarks/protected_tier/python_proof.py)

## What actually published

The business rule, trusted inputs, procedures and controls were frozen at `4e1f04b8ea4ac5caa62b99499e3f8fb419567326` against the preceding milestone at `83b08872f716245f0a9478123c15b23f41ee6a56`. Eleven candidates ran per seed, using the original tier fixture and original wrong-tier control. Every submitted snapshot was committed to a disposable local Git repository. Actual Pyright 1.1.408 emitted zero diagnostics for all 22, so all 22 also advanced the experiment's Pyright-only Git ref. Both protected publishers advanced their project HEAD on four initial submissions and declined eighteen. Every decline left the accepted HEAD and receipt unchanged. [Frozen evaluation design](../benchmarks/protected_tier/design.md) · [Recorded versions](../benchmarks/protected_tier/recorded/versions.json)

| Candidate, repeated on both seeds | Both protected publishers | Independent observation |
| --- | --- | --- |
| Correct simplification and equivalent clamp | Accepted each | All 403 cases per runtime passed for each candidate. |
| Original wrong account flag, wrong fixed preferred caller, wrong invoice relay | Rejected each with a witness | At 95 the affected preferred route charged 20% instead of 10%. The relay-only case left the policy and account correct. |
| Error only at preferred request 104729 | Rejected | Both solvers found exactly that input. The account and invoice each returned 20 instead of 10. The other 401 cases passed. |
| Fault plus removed editable obligation and examples | Rejected | An exact local account assertion was first published. Replacing its native projection or importing the entire faulty program could not weaken the enrolled rule. Python also rejected the weakened tree. |
| Rare contract failure | Rejected | The amount expression was correct. Request 104729 tripped a reachable assertion. Both gates required successful completion. |
| Removed invoice identity and local tests | Rejected for missing coverage | Ordinary type checks passed. Invoking the missing route failed in all three runtimes. |
| Only a new helper's body changed | Rejected | A valid helper refactor published first. Keeping all five protected roots byte-for-byte unchanged still caused the new helper semantics to be checked through account and invoice. |
| Correct change with pinned solver unavailable | Refused, then accepted on restoration | All 403 behavioral cases passed during the outage. Publication waited for fresh proof. |

For each candidate, the ordinary AINPL store accepted the program. Its interpreter and a standalone Wasm module instantiated in Node, plus CPython on the exact source files, ran 403 checks each. Every behavioral solver witness was also replayed separately on all three runtimes. The public tests passed even for the erroneous controls. The dynamic wrong-tier case was repaired in the same native draft or working Python tree and accepted on retry. A second edit submitted against the stale base was refused on both systems. No live branch protection was changed and no trial candidate was merged or deployed. Hosted CI replays the comparison. Local Git creation, the Pyright-only ref and the two protected project HEADs are separate observations. [Independent oracle](../benchmarks/protected_tier/oracle.py) · [Witness replays](../benchmarks/protected_tier/witnesses.py)

## Candidate and policy identities

| Seed | Native / Python policy SHA-256 prefixes | Wrong-tier Git commit | Native / Python accepted HEADs immediately before and after its refusal |
| --- | --- | --- | --- |
| 419 | `6bc27bce8de4` / `dc2204383376` | `433ead9798` | `a7d3985029d0` / `ca9f1c44cccf` |
| 683 | `3473739388d1` / `9bbf14cb8482` | `709b0bd113` | `58cb21e3ea26` / `b3b464f3403f` |

Each per-case JSON contains full Git, candidate and policy IDs, exact before/after revisions, checker findings, runtime grades and repair outcomes where applicable. Enrollment records contain the trusted role mappings and receipts. Native IDs distinguish authored or normalized program exports from the store's canonical serialization. Protected revisions bind local tool identities, so another build may produce different receipt and revision IDs. Replay compares portable candidate identities, query/dependency evidence, diagnostics, Git objects and behavior while verifying the current store's own digest chain. [All case records](../benchmarks/protected_tier/recorded) · [Seed 419 enrollment](../benchmarks/protected_tier/recorded/419-enrollment.json) · [Seed 683 enrollment](../benchmarks/protected_tier/recorded/683-enrollment.json) · [Original wrong-tier rejection](../benchmarks/protected_tier/recorded/419-dynamic.json) · [Full-import rejection](../benchmarks/protected_tier/recorded/419-erased.json)

## Reproduce offline

Use a POSIX host with Python 3.9+, Git, Node, Rust 1.89+, Pyright 1.1.408 and Z3. Provision dependencies once. In the preprovisioned review checkout the two executables under `target/protection-tools` and the debug Rust binaries are already available.

```sh
cargo build --locked
npm install --prefix ./target/protection-tools --ignore-scripts --no-audit --no-fund pyright@1.1.408
python3 -m pip install --only-binary=:all: --no-deps --target ./target/protection-tools/solver z3-solver==5.4.1.0
```

For a source-level review, start with a fresh build directory. The preprovisioned reviewer checkout provides an offline Cargo launcher at `./target/protection-tools/bin/cargo` that uses its installed toolchain and dependency cache. On an ordinary workstation, use `cargo` from PATH. The comparison accepts the rebuilt native binary through `--binary ./target/reviewer-build/debug/ainpl`.

```sh
./target/protection-tools/bin/cargo build --locked --offline --target-dir ./target/reviewer-build
AINPL_Z3="$PWD/target/protection-tools/solver/bin/z3" \
  ./target/protection-tools/bin/cargo test --locked --offline --target-dir ./target/reviewer-build -- --include-ignored
```

From the repository root, the following command runs both seeds without network or model access. Add `--seed 419 --case dynamic` for just the original wrong-tier bug. With `--out`, choose a new directory.

```sh
python3 -B benchmarks/protected_tier/compare.py \
  --pyright ./target/protection-tools/node_modules/.bin/pyright \
  --z3 ./target/protection-tools/solver/bin/z3 --out ./target/protection-replay
```

To test the ordinary CLI yourself, use a fresh directory and observe the accepted HEAD across the failed import and the subsequent valid one. The rejected CLI response contains the recoverable transaction handle. The matrix also submits ordinary JSONL edits and proves a same-draft retry.

```sh
T="$PWD/target/manual-protected-review"
for c in base dynamic correct; do
  python3 -B benchmarks/protected_tier/materialize.py --seed 419 --case "$c" --out "$T/$c"
done
target/debug/ainpl --store "$T/store" init
target/debug/ainpl --store "$T/store" import "$T/base/program.json"
target/debug/ainpl --store "$T/store" protect-tier "$T/base/native-policy.json" "$PWD/target/protection-tools/solver/bin/z3"
target/debug/ainpl --store "$T/store" head
target/debug/ainpl --store "$T/store" import "$T/dynamic/program.json"
target/debug/ainpl --store "$T/store" head
target/debug/ainpl --store "$T/store" import "$T/correct/program.json"
target/debug/ainpl --store "$T/store" get_protection
```
