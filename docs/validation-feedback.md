# Draft validation during discovery

The original discovery tool menus let a participant search, read and edit. A ranked retrieval trial reached the wholesale entry but finished with an AINPL expression that did not parse. The optional `--validation-feedback` condition adds one zero-argument operation to all four menus. It lets a participant check the current candidate and repair it before finishing.

```jsonl
{"op":"validate"}
{"ok":true,"result":{"valid":true,"diagnostics":[]}}
```

A successful tool call can return `valid:false`. Each diagnostic identifies the error and, when available, its source location, expected and actual type, or a repair suggestion. Text arms use file paths as diagnostic handles. Semantic arms use entity IDs. The reply omits the project inventory, target labels, expected caller set, held-out inputs and hidden assessment. Only `finish` invokes the task grader.

| Arm | Behavior of validation |
| --- | --- |
| AINPL semantic | Calls the compiler's ordinary `validate` against the driver's open draft. A malformed expression stays in the draft for replacement. |
| AINPL JSON text | Parses the current editable files, imports the records into a separate preview transaction, runs normal Rust validation and rolls back the preview. Malformed JSON reports its file and position. Rust record-schema errors are localized by checking records with the same deserializer. |
| Python text | Checks the current Python source, fixed public imports/signature/contracts, safe expression subset, operand types and annotated return. Syntax errors include file, line and column. |
| Python semantic | Checks the same Python subset. Its existing write operation rejects syntactically malformed expressions at edit time and preserves the current source. A parseable expression of the wrong result type can be staged and diagnosed by `validate`. |

The Python check operates on syntax and declared types without executing candidate code. The regular AINPL validator can also enforce stored tests and check supported contracts. These forms of feedback cover different properties. A valid draft can still implement the wrong business policy.

## Reproduce the repair check

Build the CLI and run the tests from the repository root.

```sh
cargo build --locked --offline
python3 -B benchmarks/discovery_test.py
python3 -B benchmarks/discovery.py --validation-feedback --baseline validation-repair
python3 -B benchmarks/discovery.py --validation-feedback --baseline wrong-target
python3 -B benchmarks/discovery.py --validation-feedback --baseline unchanged
```

For a short CI run, add `--seeds 19 --sizes 0 --fanouts 2`. A local JSONL adapter can use `--driver PATH --validation-feedback` and send `{"op":"validate"}` between edits. Additional fields are rejected. The default condition keeps its original tool menu and reference actions. These experiments used scripted drivers. A model study would also need to account for whether the participant chooses to request a check.

## Observed results

Across seeds 19 and 41, unrelated-function counts 0 and 32, caller counts 1 and 8, and four arms, the repair script staged **32 invalid drafts**. It discovered and inspected the policy through the normal reference sequence. In AINPL it wrote an incomplete conditional ending in `else` and received `E_PARSE` at `body@37`. In Python it wrote a comparison returning `bool` and received `PY_TYPE` with expected `int` and actual `bool`. In every trial it checked that the diagnostic pointed at its failed edit, repaired the current draft, validated successfully and then finished. All **32/32** trials passed the separate task assessment, including **3,536** held-out scalar comparisons.

The clean reference also passed 32/32 trials with one successful validation per trial. All 32 unchanged and 32 wrong-target controls validated successfully and subsequently failed the task assessment as expected. Tests independently checked that native validation kept HEAD fixed, removed its temporary transaction and preserved the editable candidate after failure. The original 32-trial default reference transcript reproduced byte-for-byte with the added condition disabled.

For seed 19, zero unrelated functions and one wholesale caller, the following figures include driver actions and tool replies. The task envelope is excluded. A clean final validation added one call and 71 bytes in every arm.

| Arm | Original calls / bytes | With clean final check | Deliberate error, check, repair and final check |
| --- | ---: | ---: | ---: |
| Python text | 5 / 1,288 | 6 / 1,359 | 8 / 1,743 |
| Python semantic | 6 / 1,353 | 7 / 1,424 | 9 / 1,760 |
| AINPL JSON text | 6 / 2,013 | 7 / 2,084 | 9 / 2,449 |
| AINPL semantic | 5 / 1,306 | 6 / 1,377 | 8 / 1,679 |

Rows from the opt-in condition identify it explicitly and record `validation_calls` and `invalid_reports`. Normal validation failures are informative tool replies and do not increment `tool_errors`. [Discovery task and four-arm protocol](discovery.md)
