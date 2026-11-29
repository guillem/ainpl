# Migrating an integer sentinel to a typed optional result

A credit lookup originally returns `-1` for missing credit and a nonnegative integer for a present balance. A zero balance is present. The migration changes the return type of the existing `lookup` entity to the nominal `credit_option`, with separate `absent` and `credit(int)` cases. The fixture creates this declaration through `create_type` before migration. A pre-existing public `is_present` function already consumes it. Both constructors, the type and every function keep their original logical IDs.

| Entity | Observable behavior through the migration |
| --- | --- |
| `lookup` | The old missing sentinel becomes `{"case":"absent"}`. A present balance becomes `{"case":"credit","payload":n}`, including zero. |
| `credit_or_zero` | Continues returning a nonnegative integer with a default of zero. Its signature, postcondition and stored test stay intact. |
| `has_credit` | Continues returning a Boolean. The stored test requires true for zero credit. |
| `receipt_amount` and `display_status` | These transitive callers retain their implementations and public behavior. |
| `is_present` | Its existing typed argument and both match arms continue working with the same constructor IDs. |

The two direct callers replace integer comparisons with exhaustive matches. The result is produced and consumed by the ordinary interpreter with no model involved.

## Compared operations

The snapshot driver exports the draft, discovers callers in its function bodies, edits a local copy and imports it. The scoped driver inspects the boundary function and type declaration, obtains the direct callers via `get_callers`, inspects both callers and applies signature/body edits in one `apply_edits` request. Both drivers build rewritten matches using constructor IDs fetched from the declaration.

A second condition deliberately leaves `has_credit` unchanged initially. The driver calls `validate`, receives `E_TYPE` at `has_credit/body@0` with expected type `int` and actual type `credit_option`, then repairs the missed match. The snapshot driver reuses its existing local snapshot and submits the corrected copy. The scoped driver replaces just that caller's implementation. The grader independently confirms the committed revision still returns the old integer sentinel while the draft is invalid. All conditions commit through the public transaction operation.

## Reproduction and observed results

Run the following from the repository root with the sum-type compiler built. Every JSONL row gives the exact byte and call counts for context retrieval, edits, repair and opening/committing the transaction. The counts include actual compact request bytes, transaction IDs and raw Rust responses, each with its terminating newline. Fixture setup and independent grading calls are excluded.

```sh
cargo build --locked --offline
python3 -B benchmarks/sum_migration.py --sizes 0 32
```

Set `--binary` to select another AINPL executable and `--temp-dir` to choose a directory for the scratch stores. The script exits with a failure if any behavioral or structural check fails, the missed caller escapes detection or the four modes produce different committed revision digests at a given size.

| Unrelated functions | Interface | Context response bytes | Clean calls | Clean exchange bytes | With repair, calls | With repair, exchange bytes |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 0 | Snapshot | 1,731 | 4 | 3,977 | 6 | 6,125 |
| 0 | Scoped | 1,034 | 8 | 2,251 | 10 | 2,636 |
| 32 | Snapshot | 8,207 | 4 | 16,929 | 6 | 25,553 |
| 32 | Scoped | 1,034 | 8 | 2,251 | 10 | 2,636 |

Both interfaces used two explicit repair calls. The repair phase itself exchanged **504 bytes** in the scoped arm at both sizes, compared with **2,192** and **8,668 bytes** in the snapshot arm. The scoped path paid for five separate context queries. A single export used one context query and returned all unrelated functions.

All eight trials passed. Each ran 42 checks on the original committed program and 42 on the migrated one, spanning missing and present values, zero, signed i32 limits, two direct callers, two transitive callers and the independent typed consumer. The grader also checked function identity, declaration and constructor stability, preserved contracts/tests, and the permitted set of edits. At each size, both edit interfaces and both repair conditions reached the same committed revision. These fixed scripted exchanges measure tool payload and repair work for this fixture. They provide no model-token estimate or proof of correctness for all inputs.
