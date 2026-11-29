# Engineering effort

Two fresh implementation sessions received separate full checkouts of `754356a469e6f2df49d77dbdc40c28e754a68d2b`, the public contract, one application policy to implement and the same ceiling of 16 tool calls and eight minutes. Both used the parent session's default coding model and reasoning setting. No per-run model version or token ledger was exposed. The first dispatch was AINPL and the second Python; they ran concurrently. Neither saw the other session, the grader, a generated solution or the later maintenance implementation. A separate grader authored the common workload. No hidden grader feedback was given to either implementer. Each had access to its actual compiler or type checker and a local execution backend.

| Initial policy attempt | AINPL | Python |
| --- | --- | --- |
| Deliverable | Two functions, contracts, 12 embedded examples | Two typed functions, 16 unit scenarios |
| Author-reported elapsed | Approximately one minute | 29 s from first discovery to validation |
| Author-reported outer tool calls | 5 (2 discovery, 1 edit, 2 validation) | 4 (discovery, implementation, validation and measurement) |
| Underlying operations | 9 | 13 including two clock reads |
| Repairs | Corrected a validation script that read the wrong CLI envelope. No application edit after initial submission. | None |
| Model input/output/cached tokens | Unknown | Unknown |

The independent DB oracle graded each agent's submitted policy unchanged. These counts concern the two pure functions only. The shared SQL schema, CLI, connection setup, transaction orchestration and error handling were written once by the coordinator. A separate session wrote the typed backend adapter, fresh-store AINPL build helper and Node Wasm invocation; it reported about 100 s to smoke-test the bridges, one edit and no repair rounds. Database workload, reviewer, maintenance and CI setup were additional work outside both initial author measurements. Total wall time and model tokens for that shared engineering were not instrumented. AINPL needed compilation, a foreign-function interface and one Node subprocess per decision. Python needed an in-process call through the same host. This trial did not measure service throughput or establish a general cost advantage.
