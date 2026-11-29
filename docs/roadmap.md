# Next experiments

The first milestone delivers an executable pure language, semantic editing, standalone Wasm, checked contracts and a four-arm offline benchmark. Directed file reads kept context bounded for a small repair. A second experiment replaced whole-program signature edits with a scoped operation. At 128 unrelated functions the scripted exchange fell from 17,268 to 451 tokens under one tokenizer. Whether this helps a model finish real tasks more reliably remains open.

| Order | Experiment | Evidence required before expanding the design |
| --- | --- | --- |
| 1 | Compare batched and individual semantic edits during a multi-caller migration. | Shipped atomic draft batches. All conditions reached identical revisions, including recovery after a missed caller. At 32 callers the edit took 4 calls in a batch and 37 individually. [Experiment](batch.md) |
| 2 | Test realistic retrieval, including ambiguous names, larger fan-out and a cross-module migration. Add a conventional language-server arm and a compact editable AINPL projection. | Separate discovery from editing. Compare file search, symbol search and context expansion under equivalent correctness oracles. Report failures and collateral changes. |
| 3 | Run controlled agent trials with recorded model versions, budgets and randomized condition order. | Measure all prompt/tool/retry tokens, wall time, correctness and cost per success. Account for the language tutorial and model familiarity. Any paid runs require explicit authorization. |
| 4 | Cache elaboration by entity content and dependency signature versions, with separate invalidation rules for verification. Replace full draft serialization if measurements justify it. | Implemented a single-snapshot, in-process cache. Differential tests cover call-index shifts, body, contract, signature and module edits. Fresh processes start cold. Full draft I/O and Wasm builds remain areas for measurement. [Experiment](incremental.md) |
| 5 | Prototype bit-vector SMT verification for total, loop-free integer expressions. | Implemented the optional call-free Z3 checker, vacuity reporting and witness replay in both runtimes. Solver timeouts and unsupported inputs remain open. [Verification](smt.md) |
| 6 | Add stable user-declared sum types and exhaustive matching, beginning with Option and Result. | Demonstrate a typed interface migration with stable constructor references and a specified Wasm ABI. Measure any increase in context and repair iterations. |

Effectful host capabilities, multi-target lowering, expression-level permanent IDs and collaborative graph merging require motivating workloads. Preserve the pure execution baseline when evaluating them.
