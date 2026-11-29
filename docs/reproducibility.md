# Reproducible revisions, exports and Wasm

Run the same check on each native macOS and Linux, ARM64 and x86-64 job after building the CLI.

```sh
cargo build --locked --offline
python3 -B benchmarks/reproducibility.py
```

The script initializes a fresh store, imports one of the two checked-in examples, queries HEAD, exports the program and builds Wasm. It repeats this sequence in a second independent directory for each fixture. The discount fixture exercises the primitive language and the sums fixture adds named types, constructors and matching. Each trial compares three values against the constants in the script.

| Value | Bytes covered |
| --- | --- |
| `revision` | The content-addressed revision ID after importing into a newly initialized store. It is the SHA-256 of the normalized revision manifest, including its parent. The import, HEAD and build must report the same revision. |
| `export_sha256` | Exact stdout from `ainpl --compact export_program`, including the JSON response envelope and final LF. The harness hashes the bytes directly. |
| `wasm_sha256` | Exact contents of the standalone module written by `ainpl build`. |

Each JSON output row includes actual digests and a field-by-field mismatch report. Exit status 1 marks an artifact mismatch. A failed CLI command also fails the check. For a release build, pass `--binary target/release/ainpl`. To compare against an existing primitive-only executable, also pass `--primitive-reference /path/to/older/ainpl`. These options use fresh stores for every invocation sequence.

On macOS ARM64 the pre-sum binary and the new typed binary produced identical discount values for all three fields. Both fresh-store repetitions of the typed fixtures matched their goldens. The CI matrix can independently check those same constants on the remaining platforms. This measurement covers these two fixtures and their specific revision histories.

A revision change can indicate a change in graph content, normalized storage, indexes or history. An export-only change can arise from JSON formatting or schema. A Wasm change can arise from semantics, code generation or the encoder dependency. Review the relevant source and semantic tests first. For an intentional output change, run the check on the supported platforms, compare the reported actual values, then explicitly edit the affected entries in `GOLDEN` and record the reason in the same change.
