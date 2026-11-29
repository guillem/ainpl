# Milestones and research status

AINPL tests whether a semantic interface lowers the total cost of a correct software change. A tool trace measures the cost of the operations chosen by its driver. A real agent trial additionally measures whether the agent can discover and perform those operations.

## Initial toolchain

| Milestone | Goal | Status and evidence |
| --- | --- | --- |
| Research and architecture | Identify prior art, choose a semantic representation, and state falsifiable hypotheses. | Complete for the first toolchain. The review covers verification, content-addressed storage, compiler infrastructure, projectional editors and agent interfaces. [Research](research.md) · [Decisions](decisions.md) |
| Language and execution | Run deterministic typed programs independently of a model. | Implemented in Rust with a checked interpreter, standalone Wasm and runtime contracts at internal and external call boundaries. [Language](language.md) |
| Program representation | Preserve identity through renames, moves and edits. | Implemented immutable revisions, per-entity records, indexed dependencies, semantic diffs and compatibility with older stores. [Storage](architecture.md) |
| Agent workflow | Retrieve scoped context, edit atomically, obtain diagnostics and recover a failed change. | Implemented the CLI and JSONL API. The example changes a policy, identifies its caller, rejects an invalid edit, rolls it back and executes the result in both runtimes. [Interface](interface.md) · [Example](../examples/workflow.py) |
| Evaluation harness | Compare equivalent changes with both textual and semantic tools in Python and AINPL. | Implemented nine tasks, held-out checks and negative controls. The original calibration passes 72 scripted trials. A scoped signature edit stays at 451 wire tokens with 0, 32 or 128 unrelated functions. [Benchmark](benchmark.md) |
| Publication and portability | Publish the approved AINPL name and MIT license, and exercise native macOS and Linux on ARM64 and x86-64. | Public repository with four-platform CI. The two reference programs produce byte-identical exports and Wasm across the matrix. [License](../LICENSE) · [Reproducibility](reproducibility.md) · [CI run](https://github.com/guillem/ainpl/actions/runs/46208663851) |

## Follow-up experiments

| Order | Goal | Status and evidence |
| --- | --- | --- |
| 1 | Compare batched and individual semantic edits during a multi-caller migration. | Shipped atomic draft batches. All conditions reached identical revisions, including recovery after a missed caller. At 32 callers the edit took 4 calls in a batch and 37 individually. [Experiment](batch.md) |
| 2 | Test realistic retrieval, including ambiguous names, larger fan-out and a cross-module migration. Compare a conventional language server and a compact editable AINPL projection. | Shipped six interfaces on a seeded discount migration. All six pass the reference task and reject wrong-target controls. For 32 unrelated functions and eight callers, Pyright used 1,001 scripted wire tokens and native AINPL used 978–981. [Discovery](discovery.md) · [Pyright and projection](lsp.md) |
| 3 | Run controlled agent trials with recorded model versions, budgets and randomized condition order. | Pilots complete. The 0.5B model completed 0/32 discovery trials and the 3B model completed 0/16 on the original interfaces. The runs used a deterministic counterbalanced order. In four further trials on two paired seeds, ranked lookup surfaced the public entry on both seeds, literal lookup on neither, and neither condition produced a correct edit. A broader randomized evaluation with a model that can solve the positive controls remains open. [Pilots and traces](pilot.md) · [Paired retrieval trial](retrieval-pilot.md) |
| 4 | Cache elaboration by entity content and dependency signature versions, with separate invalidation rules for verification. Replace full draft serialization if measurements justify it. | Implemented a single-snapshot, in-process cache. Differential tests cover call-index shifts, body, contract, signature and module edits. Fresh processes start cold. Full draft I/O and Wasm builds remain areas for measurement. [Experiment](incremental.md) |
| 5 | Prototype bit-vector SMT verification for total, loop-free integer expressions. | Implemented the optional call-free Z3 checker, vacuity reporting and witness replay in both runtimes. Solver timeouts and unsupported inputs remain open. [Verification](smt.md) |
| 6 | Add stable user-declared sum types and exhaustive matching, beginning with Option and Result. | Shipped flat named sums, exhaustive matches, indexed type impact and a packed Wasm ABI. Both edit paths repaired a missed caller in two operations. With 32 unrelated functions the repaired migration exchanged 2,636 bytes through scoped operations and 25,553 through snapshots. Generic and recursive types remain open. [Type example](sum-types.md) · [Migration](sum-migration.md) |
| 7 | Separate finding the policy from making a correct business-rule change. | Complete for one task. All four agents submitted the 80% wholesale cap on their first production edit and identified its three callers. A fresh reviewer reproduced the matched AINPL and Python submissions and accepted the change. [Review, costs and limitations](cap-change-review.md) |
| 8 | Migrate a policy signature and repair its callers across modules using live AINPL and Pyright sessions. | Complete for the preferred-tier task. Four of four agents repaired all three direct callers. The wrong-tier controls passed both type checkers and failed the behavioral oracle. A fresh reviewer reproduced all four candidates and accepted the migration. [Review, controls and measured effort](tier-signature-review.md) |
| 9 | Prevent an enrolled project from publishing an observable wrong-tier route through an ordinary commit. | Implemented cross-call proof and receipt-bound publication. Both protected publishers accepted four of 22 initial submissions and refused eighteen. All 22 passed Pyright. An independent source reviewer accepted the guarantee under the enrolled rule and execution assumptions. [Review and control matrix](protected-tier-review.md) |
| 10 | Change an enrolled preferred cap from 90% to 95% with an independently signed decision and fresh proof. | Complete for the single 90-to-95 change. A fresh reviewer accepted both publishers after replaying the signed transition, proof veto and subsequent ordinary commits. All six candidate trees passed Pyright. [Signed decisions, control matrix and offline review](tier-approval-review.md) |

The runtime benchmark now measures cold build, initialization and warm execution independently. The 122-byte discount module returned the same answers as its Python oracle and JavaScript comparator on 32,768 inputs. The JavaScript comparator ran faster in three local microbenchmark runs. [Runtime measurements](runtime.md)

## Next decisions

| Priority | Goal | Evidence needed |
| --- | --- | --- |
| 1 | Measure the value of retrieval and diagnostic feedback in a complete edit. | An opt-in validation tool now supports a scripted error and repair in all four interfaces. On new task families and model checkpoints, pair equivalent Python and AINPL interfaces, randomize condition order, and report success, repair calls, time limits and tokens per successful change. [Feedback condition](validation-feedback.md) |
| 2 | Decide whether to optimize storage, compilation or representation next. | Measure draft I/O, validation, emitted code and runtime separately on larger multi-module programs. Extend the type system when an application supplies a concrete need for a nested or generic value. |

Effectful host capabilities, multi-target lowering, expression-level permanent IDs and collaborative graph merging require motivating workloads. Preserve the pure execution baseline when evaluating them.
