# Required preferred-tier argument

The toolchain base is `e32f4f947f8154bb5ad5e2f1169bdeb167401e92`. The experiment compares one signature migration through AINPL's native editing API and an ordinary Python project with Pyright. Each pair starts from matched copies of an original project. Its policy takes one signed integer request and caps the allowed discount at 80%. The earlier wholesale cap experiment has its own fixtures, records and replay.

## Business requirement

Keep the original policy identity. Its new ordered, required parameters are `requested: int` and `preferred: bool`, returning `int`. A negative request receives no discount. Other requests receive at most 80% for standard orders and 90% for preferred orders. The public routes charge 100 minus the allowed discount. The standard wholesale route uses the standard tier, the preferred wholesale route uses the preferred tier, and the route receiving a tier flag follows that input. Keep public route signatures, checkout, refunds and unrelated behavior unchanged. Repair the direct production callers and report them separately from indirect production dependents. Adapt existing one-argument policy examples to the standard tier, retaining their assertions, inputs and expected results. Additional tests are allowed.

## Matched sessions

| Order | Condition | Seed | Initial information |
| ---: | --- | ---: | --- |
| 1 | Known AINPL | 419 | Business request and policy ID |
| 2 | Known Python + Pyright | 419 | Business request and qualified policy symbol |
| 3 | Blind Python + Pyright | 683 | Business request |
| 4 | Blind AINPL | 683 | Business request |

Run four fresh sessions serially with the same available coding model, reasoning effort, 40 domain operations plus a terminal submission and a 600-second limit from first gateway access. Give each a separate editable project and gateway. Store the grader, oracle, baseline and other transcripts outside the project. Isolation is by participant instruction on a shared machine. Both interfaces expose edits, their real diagnostics, public tests and execution. Agents choose their own actions. No oracle feedback during implementation. Preserve incomplete or rejected submissions, including invalid drafts. Report any additional assisted attempt separately.

## Independent acceptance

- Reconstruct the exact submitted AINPL revision and exported program digest, or its final invalid draft if publication failed. For Python use a digest of all sorted relative source paths and exact file bytes. Evaluate the submitted candidate. Record incomplete submissions as such.
- Check target identity, exact ordered types, required arguments and result, direct call edges and public route signatures. Distinguish the three direct repairs in separate modules from the relay that indirectly depends on the policy. Compare contracts, original example intent and collateral production changes against the generated original project.
- Compute expected policy, route and unrelated results from the stated business rules independently of the implementation. Include signed i32 extrema, negatives, zero, both sides of each cap, 95, deterministic held-out inputs and both Boolean values for conditional routes. Check every function. Execute native code in the interpreter and in a separately instantiated import-free Wasm module, and the Python project in CPython with pinned Pyright 1.1.408 and public tests.
- Exercise four controls in both languages on both seeds. The original one-argument policy must fail migration checks. Omitting the preferred caller's new argument must yield an arity diagnostic from native validation or Pyright. Passing a constant false in the dynamic caller is well typed and must fail the oracle for that route and its relay on eligible preferred requests. A complete reference migration must pass. Record actual checker observations even if public tests pass a bad change.
- On each successfully submitted native migration append the exact two-tier clamp postcondition to a separate audit copy. Check unrestricted entry and both signed i32 and Boolean domains with Z3. Report satisfiability, vacuity and solver scope separately from the caller behavior.
- Report domain requests in chronological order, including failed requests. Use consistent stages across arms: setup/submission, navigation/reads, edits, validation/execution/diff. A batch counts as one gateway request; item counts describe its contents separately. Report diagnostic and repair rounds from the actual timeline, including intentional partial probes. Record gateway and whole-session times, model identity, actual provider token counts and their cached input subset if available. Usage the platform does not expose is unknown. Byte counts for the metered gateway are a separate measure.
- Give a fresh reviewer only the repository and the review record. Ask for reconstruction of every candidate, actual decisive checks and controls, inspection of scope and an ACCEPT or REQUEST CHANGES verdict. Correct any reproducibility gaps in the record and repeat the handoff if needed.
