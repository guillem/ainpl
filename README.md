# AINPL

AINPL is a working experimental language for editing software by semantic identity. An agent can ask for one function and its direct dependencies, replace its implementation in a draft, and check which callers the edit could affect. A successful commit publishes a deterministic revision that compiles to standalone WebAssembly.

The research question is whether this reduces the **total cost of a correct change**, including finding context, repairing errors, preserving contracts and verifying the result. The first benchmark compares identical tasks through file and semantic tools in both Python and AINPL.

## Run the example

Build with Rust 1.89 or later and Cargo. The example and integration tests also use Python 3.9+ and Node.js with built-in WebAssembly support. After the first dependency fetch, the build and all default workflows run offline.

```sh
cargo fetch --locked
cargo build --locked --offline
python3 examples/workflow.py
```

The example creates two functions in a temporary store. Lowering a discount cap from 100% to 80% changes the payable percentage on a requested 95% discount from **5 to 20**. The impact query finds the unchanged caller. A subsequent edit returning a Boolean where an integer is required fails with `E_TYPE`. The example rolls it back and checks that the interpreter and a separately instantiated Wasm module both return 20.

To keep an editable program on disk, run these commands from the repository root. The default store is `program.ain/`.

```sh
target/debug/ainpl init
target/debug/ainpl import examples/discount.json
target/debug/ainpl project f_pay
target/debug/ainpl get_context '{"id":"f_pay"}'
target/debug/ainpl run f_pay 95
target/debug/ainpl build discount.wasm
node -e 'const fs = require("node:fs"); const m = new WebAssembly.Module(fs.readFileSync("discount.wasm")); console.log(new WebAssembly.Instance(m).exports.f_pay(95))'
```

Both executions in this second example return 5 because it uses the original fixture. The module has no imports or runtime dependency on Rust, AINPL, a network connection or a model.

## What the prototype implements

- Pure typed functions over wrapping signed 32-bit integers, Booleans and user-declared sum types. Each sum has named constructors and statically exhaustive pattern matching. Functions support immutable local bindings, conditional evaluation, short-circuit operators and calls by stable ID.
- A versioned semantic graph, per-entity JSON objects, independent implementation and contract fields, semantic diffs and reproducible exports. The primitive type IDs are fixed by the format.
- A CLI and streaming JSONL API with function-scoped context, queries, edits, multi-operation transactions, validation and optimistic conflict detection.
- A common checked instruction representation, reference interpreter, direct Wasm backend and differential execution tests.
- Preconditions and postconditions enforced at every call. A small verifier can establish a call-free contract by exhausting up to 256 input tuples of Booleans and finite sum types. General functions report sampled evidence or a counterexample. See the [language and evidence specification](docs/language.md).

Publication validates the whole candidate. A long-lived agent session reuses unchanged instructions and evidence, and rechecks affected callers. A sum declaration currently supports one optional primitive payload per case. Generic and recursive data types and external effects remain future experiments. [Incremental validation](docs/incremental.md) · [Typed example](docs/sum-types.md)

## Reproduce the checks

```sh
cargo fmt --all --check
cargo clippy --locked --offline --all-targets -- -D warnings
cargo test --locked --offline
python3 -B benchmarks/run.py --sizes 0 32
python3 -B benchmarks/run.py --sizes 0 --baseline unchanged
```

The first four-arm calibration completed all 72 scripted reference trials. All 36 unchanged controls failed as expected. For one targeted repair, scripted action and response bytes stayed constant as 32 unrelated functions were added in every arm. A follow-up changed the native signature edit from a whole-program round trip to a scoped operation. Its scripted exchange stayed at **451 wire tokens** with 0, 32 and 128 unrelated functions using the same tokenizer. The original path grew from 628 to 17,268 tokens over those sizes. The [benchmark methodology and results](docs/benchmark.md) give the counts, tools, controls and limitations.

The local-model trials show where the scripted results stop generalizing. On the original discovery task, a 0.5B checkpoint passed 0/32 trials and a 3B checkpoint passed 0/16. In a four-trial follow-up, ranked search surfaced the right public entry point in both ranked trials. In both ranked trials the model edited the public entry, left its policy dependency unchanged, and produced a draft that failed to parse. No condition demonstrated a lower cost per successful model edit. [Pilot results](docs/pilot.md) · [Matched retrieval trial](docs/retrieval-pilot.md)

## Continue development

| Read | Purpose |
| --- | --- |
| [Research review](docs/research.md) and [decision records](docs/decisions.md) | Prior art, unresolved hypotheses and reasons for the initial design |
| [Language specification](docs/language.md) | Grammar, evaluation, contracts, proof scope, compiler pipeline and Wasm ABI |
| [Working sum types](docs/sum-types.md) and [migration experiment](docs/sum-migration.md) | Distinguish a missing balance from zero and migrate callers through a recoverable transaction |
| [Reproducible artifacts](docs/reproducibility.md) | Compare pinned revision, export and Wasm digests across the supported platforms |
| [Runtime comparison](docs/runtime.md) | Time an import-free Wasm export and equivalent JavaScript against an independent oracle |
| [Architecture and storage](docs/architecture.md) | Stable IDs, record schema, revision format, locking and Git workflow |
| [Agent interface](docs/interface.md) | Request fields, responses, diagnostics and transaction recovery |
| [Editable projections](docs/projection.md) | Read and replace a full function or type declaration through a compact textual representation |
| [Optional integer verifier](docs/smt.md) | Prove call-free contracts with Z3 or replay a counterexample in both runtimes |
| [Local-agent pilot](docs/pilot.md) | Controlled offline trials, actual model usage, per-turn transcripts and failure analysis |
| [Wholesale cap change review](docs/cap-change-review.md) | Four live edits, a frozen behavioral oracle and independently replayable submissions |
| [Preferred-tier signature migration](docs/tier-signature-review.md) | Four live multi-module edits, partial-migration diagnostics and behavioral replay |
| [Protected publication](docs/protected-tier-review.md) | Cross-call proof at AINPL commit, a Python protected publisher and a Pyright-only comparison |
| [Approved policy transitions](docs/tier-approval-review.md) | Replay an independently signed 90% to 95% cap change and inspect both publishers’ evidence |
| [Local seat reservation service](examples/reservations/README.md) | Run AINPL/Wasm or Python with SQLite, then reproduce competing clients and inspect persisted ownership |
| [Reservation runtime reuse](docs/reservation-runtime-review.md) | Compare warm Wasm, per-decision Node and in-process Python under real SQLite contention |
| [Embedded Wasm reservation service](docs/reservation-embedded-review.md) | Compare launch-to-first-success and contended bookings for in-process Wasmtime, a reused Node worker and Python |
| [Cross-module discovery](docs/discovery.md) | Seeded discount policies, independent fan-out and unrelated code, held-out grading and controls |
| [Ranked symbol retrieval](docs/retrieval.md) | Compare natural-language queries and literal symbol lookup against known targets and controls |
| [Validation feedback](docs/validation-feedback.md) | Reproduce an invalid edit, inspect its diagnostic and repair it in each of the four discovery interfaces |
| [Language-server and projection comparison](docs/lsp.md) | Real Pyright call hierarchy and compact AINPL files on the same discovery task |
| [Batch edits](docs/batch.md) | Multi-caller migrations, recovery and measured request counts |
| [Benchmark guide](docs/benchmark.md) | Reproducible experiments, metrics, controls and local driver protocol |
| [Roadmap](docs/roadmap.md) and [agent conventions](AGENTS.md) | Next experiments, acceptance criteria and repository conventions |

AINPL stands for AI-Native Programming Language. The project is licensed under the [MIT License](LICENSE).

The release build and end-to-end tests were exercised on macOS ARM64 with stable Rust 1.100.1, and the test suite also passed on Rust 1.89.0. The hosted CI matrix has run the toolchain and benchmark natively on macOS and Linux, each on x86-64 and ARM64. [Four-platform CI run](https://github.com/guillem/ainpl/actions/runs/46207106364)
