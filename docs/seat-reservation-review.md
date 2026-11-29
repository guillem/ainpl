# Two customers, one seat

The AINPL/Wasm and Python services both give one customer the seat and tell the other who holds it. **SQLite supplies the same exclusivity guarantee in both arms.** AINPL runs the booking and cancellation decisions on a real backend with the existing compiler. A Python host opens the database, performs SQL, commits and reports the result. This milestone measures a local stateful service, with no reservation-specific toolchain changes. [Run the service](../examples/reservations/README.md) · [Frozen contract](../examples/reservations/contract.md)

**Independent reviewer verdict — ACCEPT.** A fresh reviewer rebuilt from clean checkout `9e53d8a28157f32a3e709bb7688546147badbf84` using only this record and the supplied offline tools. Their own probe used seat (2147483647, 37) and two live client processes per arm. AINPL booked customer 1007; Python booked 1009. Both losing replies identified the stored winner, and fresh connections found exactly one hold. The reviewer followed each history through a rejected nonowner cancellation, owner confirmation, rebooking by the loser and a new service process observing the new owner. They reproduced the staged failure, matched the original and final Wasm digests, checked the compiler and database parity, and found no material gap. [Independently reviewed source](https://github.com/guillem/ainpl/tree/9e53d8a28157f32a3e709bb7688546147badbf84) · [Reviewer's separate observations](../benchmarks/reservations/recorded/independent-review.json)

## What was compared

| Responsibility | AINPL arm | Python arm |
| --- | --- | --- |
| Application decision | Two pure AINPL functions classify an insert, distinguish the original owner from a competitor, and decide whether cancellation is permitted. The final deletion contract requires the current owner's confirmation. | Two typed Python functions implement the same decision ABI. |
| Execution | Validate and import a fresh AINPL revision, build standalone Wasm, launch Node once per decision and call its export. | Call the typed function in the existing CPython service process. |
| Storage and client interface | Same Python CLI, CPython sqlite3 driver, transaction code, SQL schema, wire responses and durability settings in both arms. | Same as AINPL. |
| Static and runtime evidence | 12 initial and 14 final stored examples validated on import and executed separately in standalone Wasm. The compiler's integer-contract evidence and runtime guards concern individual calls. | Actual Pyright 1.1.408 analyzed five Python files, including service, policy, adapters and tests, with zero diagnostics in both versions. Two test methods exercised 16 policy scenarios per version. |
| Exclusivity | SQLite composite primary key on the active hold and serialized write transactions. | Identical database guarantee. |

The language has no SQLite or host I/O primitive. Its role ends at comparing integer identities and returning a decision code. The host supplies observed facts, translates the code, guards a DELETE against the requesting owner and replies only after COMMIT. The Wasm bridge pays for a Node process while the writer transaction is open. Neither checker establishes disk durability, client authentication or concurrency correctness. The two fresh implementers completed their pure-policy tasks in about a minute and 29 seconds respectively. The common host, Wasm integration, database grader and review are additional costs. Model token usage is unknown. [Application source](../examples/reservations) · [Matched session scope and effort](../benchmarks/reservations/effort.md)

## Database and observations

An active hold is one row with positive i32 performance, seat and owner. Each arm used its own DB file, SQLite 3.54.1 and the identical schema. Each CLI command opens a new connection. Writes use WAL, synchronous FULL, read-uncommitted off, foreign keys on, a 1500 ms SQLite busy timeout, no application retry loop and BEGIN IMMEDIATE. The composite primary key atomically prevents two rows for the same performance and seat. INSERT ON CONFLICT DO NOTHING reads the effective owner within that transaction. Cancellation deletes only the requested key and owner. Closing a failed transaction rolls it back. The guarantee assumes an initialized, trusted schema and SQLite-compatible local filesystem locking and synchronization. The trial exercised service process restarts and reopened files; power-loss recovery was outside its scope. [Exact schema](../examples/reservations/schema.sql) · [Transaction and CLI implementation](../examples/reservations/service.py)

For each competing pair the grader held an independent SQLite writer, spawned two service processes and collected their trace callbacks for BEGIN IMMEDIATE while both were still alive. It released the writer only after both had reached that boundary. An independent read-only connection then compared all committed rows and both replies with the legal serial orderings of a separate state machine. Distinct seats in the same performance and identical seat numbers in different performances both booked successfully. The following real same-seat history shows why either client may win. [Oracle](../benchmarks/reservations/oracle.py) · [Concurrency driver](../benchmarks/reservations/replay.py) · [Frozen workload](../benchmarks/reservations/workload.json)

| Initial same-seat race on (711, 19) | AINPL | Python |
| --- | --- | --- |
| Independent client processes | 13208 and 13209 | 13281 and 13282 |
| Booked / conflict | 403 booked, 887 saw owner 403 | 887 booked, 403 saw owner 887 |
| Persisted ownership | Exactly one row, owner 403 | Exactly one row, owner 887 |
| Follow-up | Owner retry returned already_booked. Losing customer could neither cancel nor book the hold. After the owner cancelled, the loser booked it. The previous owner's later cancellation was forbidden. | Same history with winner and loser exchanged. |

The initial and final suites passed 24 and 25 recorded observations per arm respectively, including the three two-client schedules. A direct duplicate INSERT on a reopened database failed at the primary key. Holding a writer through timeout produced exit 75 with a busy reply. A real statement abort, a failure deferred until COMMIT, and an unavailable policy backend each returned an error and left no new reservation. After the fault was removed a fresh request succeeded. The finite schedules exercise the implementation. They do not exhaust all interleavings. Customer IDs are trusted inputs, so this local protocol supplies no authentication. A retry uses the current owner; a lost reply followed by an intervening cancellation or rebooking carries no exactly-once guarantee. [Original observations](../benchmarks/reservations/recorded/initial.json) · [Final observations](../benchmarks/reservations/recorded/confirmed.json) · [Deferred commit control](../benchmarks/reservations/commit_control.json)

## Maintenance and identities

The original owner could cancel without confirmation. Before the maintenance edit, the grader applied the new expectation to the unmodified service. Both arms returned cancelled/null and removed (541, 17, 223). The expected reply was confirmation_required/223 with the row retained. A fresh maintenance agent changed the two cancel_plan functions and their policy tests, strengthened the native contract and preserved the function identity. Both final implementations check absence and owner mismatch before confirmation. The schema, host, booking functions and adapters remained the same. [Actual staged failure](../benchmarks/reservations/recorded/staged.json) · [Maintenance diff](https://github.com/guillem/ainpl/commit/6cfddda6ced4c3aa3facee5d4efcb3eec53961cd)

| Identifier | Initial service | Confirmed cancellation |
| --- | --- | --- |
| Application Git revision | `5d76e6292f1704efdef662265e0631496a770545` | `6cfddda6ced4c3aa3facee5d4efcb3eec53961cd` |
| Accepted AINPL policy revision | `b04cb335906b31a298424561444032fdd2a359d884cd4fbe05a7085c2a84949d` | `2c05796bd4988bd9efd9b26684588b55c5441a3b648072711d5e34404804c588` |
| Wasm SHA-256 prefix | `ed2b95c4c11a` | `a149580f0472` |

Compiler baseline is `e3d0371069906e55c1ac3708c4976339fd24f213`. Its `src` Git tree is `46bb453eeeb0aa22d690c7f31029d40285042f70`; Cargo.toml and Cargo.lock also match. The requirement froze at `754356a`. The measurement used CPython 3.15.2, Node 26.13.1, Rust 1.100.1, Git 2.56.1 and SQLite 3.54.1. The verification record includes the SQLite source identifier and CPython extension digest. Recorded results include process IDs, monotonic timestamps, original exit codes and replies. The local scratch-directory prefix is rendered as `trial/`. The combined verification record describes a separate complete rerun; its relative grading paths are recreated in the output directory. [Full digests, versions, Pyright findings and rollback evidence](../benchmarks/reservations/recorded/verification.json)

## Offline reproduction

Use a full clone containing the initial application revision and the compiler baseline. To reproduce the reviewed source exactly, check out `9e53d8a28157f32a3e709bb7688546147badbf84`. Supply local Cargo dependencies, Rust, CPython 3.11+ with SQLite 3.33+, Node and installed Pyright 1.1.408. The clean review checkout provides an offline Cargo launcher and Pyright under the ignored paths below. Elsewhere use `cargo` and your own installed Pyright path. Run from the repository root and choose a new output directory. The command builds the compiler from source, reconstructs the old service from Git, and exercises both service versions locally.

```sh
C=./target/reservation-tools/bin/cargo
P=./target/reservation-tools/node_modules/.bin/pyright
"$C" build --locked --offline --target-dir ./target/review-build
B="$PWD/target/review-build/debug/ainpl"
R="$PWD/target/seat-review"
python3 -B benchmarks/reservations/verify.py --out "$R" --binary "$B" --pyright "$P"
```

Inspect `$R/verification.json` and the two `$R/{initial,confirmed}/grading/results.json` files. The staged run retains the actual wrong reply and rows. For a separate client observation, use the normal CLI below and inspect the database directly after the clients exit. Simultaneous submissions can return in either order. The recorded suite additionally requires proof that both service processes were live at the database write boundary.

```sh
app="$R/confirmed/source/service.py"
db="$R/manual.sqlite3"
python3 -B "$app" --arm ainpl --wasm "$R/confirmed/policy.wasm" --db "$db" init
python3 -B "$app" --arm ainpl --wasm "$R/confirmed/policy.wasm" --db "$db" book 81 9 13 &
python3 -B "$app" --arm ainpl --wasm "$R/confirmed/policy.wasm" --db "$db" book 81 9 17 &
wait
python3 -B "$app" --arm ainpl --db "$db" show 81 9
python3 -c 'import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute("SELECT * FROM reservations").fetchall())' "$db"
```

Use a second database and `--arm python` for the equivalent Python experiment. [Replay implementation](../benchmarks/reservations/verify.py)
