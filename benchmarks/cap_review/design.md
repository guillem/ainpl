# Wholesale cap change, frozen design

The starting toolchain is commit `1396e3b710d987703d3fa5866fce5840964319c0`. This is a single business change with a known-location control and a separate discovery pair. The unit of comparison is one fresh coding-agent session editing one seeded project.

## Requirement delivered to each implementer

> Reduce the wholesale discount cap from 100% to 80%. A wholesale customer requesting a 95% discount should pay 20%. Preserve the treatment of negative discounts, the checkout and refund policies, all public interfaces, existing contracts and existing examples. Identify the production functions that directly call the policy you change. You may add tests.

All sessions receive the same requirement, a language-specific tool catalog, submission instructions, deadline and action budget. The first pair also receives the stable policy ID or corresponding Python symbol. The second pair receives the business request without a target, seed, fixture map or caller count.

| Order | Entry information | Language and tools | Seed |
| ---: | --- | --- | ---: |
| 1 | Known policy | AINPL semantic API | 211 |
| 2 | Known policy | Python source and Pyright | 211 |
| 3 | Discovery | Python source and Pyright | 307 |
| 4 | Discovery | AINPL semantic API | 307 |

Run serially in this order. Use a fresh Codex agent with the same inherited model and reasoning setting for each attempt. Give each its own project directory and restrict project actions to its gateway, one JSON operation per invocation. The two tool catalogs reflect the interfaces under test. Both support validation and public tests or examples. Use a 10-minute work budget and 28 domain operations, plus one terminal submission. The gateway measures work from first access. Record session launch separately. Keep gateway instrumentation, immutable baseline, oracle, held-out inputs, grading results and other participants' transcripts outside the editable project.

## Acceptance criteria

1. The wholesale policy returns the accepted discount `min(80, max(0, requested))`. All its production routes return the payable percentage `100 - accepted`. Check the old and new cap boundaries, neighboring values, zero, negative inputs, signed 32-bit extrema, 95, and seeded held-out cases. Apply the original channel-specific rules to every checkout and refund route.
2. Check that only the wholesale policy implementation changed, allowing additive tests. Check original contracts, examples, declarations and interfaces against the independently generated base. Grade the exact production caller set, excluding test functions. A general 0–100 range check alone is insufficient to establish the policy change.
3. Run the same oracle cases in the AINPL interpreter and a separately instantiated standalone Wasm module or in the Python interpreter for Python submissions. Run public tests and Pyright for Python, and native validation and stored examples for AINPL. Both an unchanged project and a checkout-only edit must fail for the expected business reasons for each seed and language. The wrong-target control must genuinely change checkout behavior.
4. Record the submitted immutable revision or Python source-tree digest and reconstruct it before grading. A grade requires the claimed candidate identity to match the bytes being executed. Keep missing, rejected or incomplete attempts in the table. A separately labeled guided attempt is permitted only if neither native attempt yields a reviewable change.
5. Preserve the observed action/reply sequence, wall and gateway time, search/navigation, edits, failed validation and repair, and counted operations. Report actual model usage if exposed for that session. Unavailable token usage is unknown. No token estimate substitutes for a model-usage measurement. Effort and success describe these four attempts.
6. A fresh reviewer receives the repository and the review record. It reconstructs candidates, reruns decisive checks, inspects scope and reports accept or request changes with reasons. Record any missing handoff fact and repeat review from the revised record if necessary.

An optional independent native check appends the exact postcondition `result == (if requested < 0 then 0 else if requested > 80 then 80 else requested)` to an audit copy of the submitted policy and runs the existing bit-vector verifier with Z3. The copy must have no entry preconditions. Record solver status, vacuity and scope separately from the submitted contract and the behavioral grade.
