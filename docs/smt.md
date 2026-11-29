# Optional Z3 contract verification

`ainpl-smt` examines a single function in an exported program, including an uncommitted snapshot. The regular verifier and transaction policy run independently. A solver result describes the supplied snapshot at the time of the command.

## Run it

Install a Z3 executable on `PATH`, or pass its path with `--z3`. Counterexample replay also uses Node.js on `PATH`. Build the two Rust binaries and check the example's discount cap over all 4,294,967,296 input values.

```sh
cargo build --locked --offline
target/debug/ainpl-smt examples/discount.json f_cap
```

Z3 5.4.1 returned `proven`, with `entry_query: sat`, `violation_query: unsat` and `vacuous: false`. This establishes that every signed i32 input produces a discount between 0 and 100 under the specified semantics.

This snapshot makes overflow observable.

```sh
target/debug/ainpl-smt - next <<'PROGRAM'
{"modules":{"main":{"id":"main","name":"main"}},"functions":{"next":{"id":"next","name":"next","module":"main","params":[{"name":"x","ty":"int"}],"returns":"int","body":"x + 1","contract":{"ensures":["result > x"]}}}}
PROGRAM
```

The counterexample is `[2147483647]`. Its result wraps to −2147483648, the interpreter identifies `contract.ensures[0]`, and the exported Wasm function traps for the same argument.

To analyze a live store, extract the JSON program from the CLI response. Supply `{"tx":"…"}` as the argument to `export_program` for a draft.

```sh
target/debug/ainpl --compact export_program |
  python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["result"]))' |
  target/debug/ainpl-smt --timeout-ms 5000 - f_cap
```

## Evidence and translation

The verifier first performs the usual structural and static language checks on the snapshot. It supports functions whose bodies, entry clauses and exit clauses contain only literals, variables, local bindings, conditionals and the built-in integer and Boolean operators. A call anywhere in the selected function gives `unverified` with `unsupported_calls`, including a call in an unreachable branch. A selected function that uses a sum type reports `unverified` with `unsupported_sum_types`. Other statically valid functions in the snapshot may use sums or call one another. This command verifies the selected contract. Run the ordinary validation operation to execute stored tests.

Each `int` becomes an SMT-LIB bit vector of width 32. Addition, subtraction, multiplication and negation operate modulo 2³². Ordering uses signed bit-vector comparisons. A Boolean remains a Boolean. Each `let` receives a fresh binder. Function parameters and the result receive generated SMT symbols independent of user names. Branches use `ite`. All operations in the supported fragment are total, so ordinary Boolean conjunction and disjunction preserve the truth of short-circuit expressions. Model values are decoded back to typed AINPL arguments, including signed two's-complement integers. [SMT-LIB fixed-size bit vectors](https://smt-lib.org/theories-FixedSizeBitVectors.shtml) · [Z3 bit-vector operations](https://microsoft.github.io/z3guide/docs/theories/Bitvectors/)

Let **P** be the conjunction of entry clauses and **Q** the conjunction of exit clauses with `result` bound to the translated body. Each absent conjunction denotes true.

1. Check satisfiability of **P**. An unsatisfiable entry domain yields `proven` and `vacuous: true`.
2. If entry is satisfiable, check **P ∧ ¬Q**. Unsatisfiability yields `proven` and `vacuous: false`.
3. On satisfiability, request parameter values from Z3. Run the function with those arguments in the interpreter and in a fresh Node WebAssembly instance. Report `disproven` only when the interpreter attributes a failed postcondition to the selected function and the same arguments trap in Wasm. Wasm exposes the trap at the ABI, while the interpreter names the clause.

| Status | Evidence | CLI exit |
| --- | --- | --- |
| `proven` | Z3 reported unsatisfiability for the entry domain or for the existence of a violation. | 0 |
| `disproven` | Both runtimes reproduced a solver witness. The report includes typed arguments and the interpreter diagnostic. | 1 |
| `unverified` | The reason identifies unsupported calls, a deadline, solver uncertainty or failure, missing software, unusable output, or a replay failure. | 2 |
| `no_contract` | No entry or exit clause was declared. | 2 |
| `error` | The invocation or the snapshot failed validation. A diagnostic goes to stderr. | 2 |

The default deadline is 5,000 ms, configurable from 1 through 60,000. The solver probes and replay share one deadline after static checking. Each solver query receives the remaining timeout. The process supervisor terminates a subprocess that exceeds the deadline. If Z3's own timeout returns `unknown` first, `solver_unknown` includes Z3's reason. A malformed model or a replay disagreement leaves the claim open. The report records the solver version. Proofs trust the parser, type checker, translation of this fragment and Z3's answer. This backend emits no independently checkable certificate. [Z3 solver parameters](https://microsoft.github.io/z3guide/programming/Parameters/)

## Reproduce the conformance tests

The ordinary test suite checks unsupported inputs and exercises timeout, unknown, malformed model, missing solver and replay-mismatch paths using small controlled subprocesses. The optional suite requires real Z3 and Node. It covers signed overflow on both integer boundaries, vacuity, branching, shadowing, mixed Boolean and integer arguments and a nullary witness.

```sh
cargo test --locked --offline --test smt -- --include-ignored
```

Set `AINPL_Z3` to an absolute executable path when running the tests with a separately installed solver. For an isolated CI installation on Linux, use the Z3 project's `z3-solver` wheel in a temporary directory.

```sh
python3 -m pip install --only-binary=:all: --no-deps --target "$RUNNER_TEMP/ainpl-z3" z3-solver==5.4.1.0
AINPL_Z3="$RUNNER_TEMP/ainpl-z3/bin/z3" cargo test --locked --test smt -- --include-ignored
```
