# Incremental validation within an agent session

A long-lived `ainpl api` process caches its most recent statically valid, normalized snapshot. Both `validate` and `commit_transaction` use this cache. Stored tests or contracts can fail in that snapshot. Reuse preserves those failures. A new process starts cold. Each operation still reads the snapshot selected by its draft or revision handle.

Two kinds of work have different invalidation rules.

- **Elaboration** translates an expression into typed instructions. Reuse requires an equal function record and unchanged signatures and numeric Wasm target indices for every direct call. Calls in contracts count. A change to a callee's body can preserve a caller's instructions.
- **Evidence** includes test results, sampled or exhausted contract reports and their diagnostics. A changed function record invalidates its evidence and that of every transitive caller in the checked graph. A callee body change can therefore invalidate evidence while preserving caller instructions. If IDs shift uniformly due to insertion, stale instruction operands are rebuilt, and unchanged logical behavior can retain its evidence.

Any edit to the collection of sum type declarations invalidates all cached instructions and evidence. A change in constructor order can change compiled tags even when function source is identical.

Whole-program namespace checks, call-cycle detection, store I/O and final report assembly still run. The cache holds a single snapshot in memory, so restarting or switching toolchain versions starts a new cache. Wasm builds currently lower the complete selected program. Request `{"op":"validate","tx":"…","profile":true}` to include the snapshot size, number of functions whose original elaboration was reused and number whose evidence was reused in `work`. Output without profiling retains the original wire shape.

## Measurement

```sh
cargo build --release --locked
python3 -B benchmarks/validation.py --binary target/release/ainpl --sizes 0 32 128 --repeats 7
```

The benchmark edits one function with one caller, varies the number of unrelated contracted functions, alternates measurement order and requires equal fresh and warm evidence on every edit. Time includes the JSONL request, draft I/O and report output. Each cold process answers a head query before measurement. The table shows a single local release-build run on macOS ARM64.

| Unrelated functions | Elaboration reused | Evidence reused | Fresh median ms | Warm median ms |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 1 of 2 | 0 of 2 | 0.149 | 0.150 |
| 32 | 33 of 34 | 32 of 34 | 0.410 | 0.305 |
| 128 | 129 of 130 | 128 of 130 | 0.847 | 0.684 |

The warm path had similar cost on the tiny fixture. At 128 unrelated functions it re-evaluated the edited function and its caller. Processing the complete snapshot and returning its evidence still costs time as the program grows.
