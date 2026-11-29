# Reusing Wasm for seat reservations

A persistent AINPL reservation session now runs bookings and cancellations in one Node process with one loaded WebAssembly module and instance. On the recorded Apple M6, it served **485.4 successful hot-seat bookings/s**, up from **7.6** with a fresh Node process per decision. In-process Python served **497.8**. Each successful hot-seat booking was paired with a correctly reported conflict. [Service entry point](../examples/reservations/README.md#reuse-one-wasm-instance-across-requests) · [Frozen design](../benchmarks/reservation_runtime/design.md)

## Measured result

| Runtime | Low load bookings/s | Hot replies/s | Hot bookings/s | Hot round-trip p50 / p95, ms | Hot writer held p50, ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Wasm, spawn per decision | 16.1 | 15.2 | 7.6 | 99.775 / 157.560 | 60.557 |
| Wasm, reused instance | 1,001.1 | 970.8 | 485.4 | 1.448 / 2.134 | 0.288 |
| Python, in process | 1,036.1 | 995.6 | 497.8 | 1.237 / 2.034 | 0.184 |

There were 144 steady-state requests for each of the six cells above (864 total). Each arm booked all 144 low-contention seats. Each hot arm had 72 bookings, 72 conflicts, zero busy replies and zero errors. Low-load round-trip p50/p95 was 61.827/65.348 ms for spawn, 0.938/1.306 ms for reuse and 0.897/1.363 ms for Python. Across the six hot rounds, throughput ranged from 13.2–15.9, 951–985 and 972–1,025 responses/s respectively. The reused arm reached 97.5% of Python's pooled hot throughput and 96.6% of its low-load throughput in this run. [Per-round observations and runtime counters](../benchmarks/reservation_runtime/recorded/cells.jsonl) · [Raw request timings](../benchmarks/reservation_runtime/recorded/requests.jsonl) · [Aggregates and latency by outcome](../benchmarks/reservation_runtime/recorded/summary.json)

| Median timing | Wasm spawn | Wasm reuse | Python |
| --- | ---: | ---: | ---: |
| Cold host launch to ready, ms | 24.01 | 24.23 | 24.27 |
| First booking in a fresh host, ms | 73.92 | 73.56 | 12.93 |
| Hot adapter call inside transaction, µs | 60,223 | 36.9 | 1.5 |
| Hot policy call itself, µs | 28.19 | 0.33 | 0.21 |

Node initialization happens on the first policy decision, including in the reused arm. Warm reuse removes process creation, compilation and instantiation from subsequent writes. It retains pipe and JSON overhead; Python calls the function directly. The policy-only timer covers the actual export or Python function call and includes clock/call overhead, which matters for these sub-microsecond functions. Wait and writer-held times are recorded separately. The latter runs from acquisition of BEGIN IMMEDIATE through COMMIT and excludes connection close. Round trip also includes opening/configuring SQLite, scheduling, JSONL transport and receipt of the response. [Timing implementation](../benchmarks/reservation_runtime/timing.py) · [Worker lifecycle](../examples/reservations/backend.py) · [Actual Wasm execution](../examples/reservations/invoke.mjs)

## What was held constant

The starting revision was `7f1fe739df69895b772baaa7cabd97f28e2720b5`. The criteria were frozen at `4019c7b`; the measured source was `07d035bf1c5c1051eeadd2d68fa5607a675add4f`. The complete compiler source tree (`46bb453eeeb0aa22d690c7f31029d40285042f70`), Cargo manifest and lockfile, both application policies, SQL schema and original oracle match baseline. The AINPL revision is `2c05796bd4988bd9efd9b26684588b55c5441a3b648072711d5e34404804c588` and its Wasm SHA-256 is `a149580f0472606430934ee880ddc8ed49aa878f0bc24e880fb7094cc8d7a61a`. Actual Pyright 1.1.408 checked the five Python source files with zero diagnostics. [Pyright output](../benchmarks/reservation_runtime/recorded/pyright.json) · [Prior service experiment](seat-reservation-review.md)

Each arm used the same JSONL host, with two independent service processes and a fresh SQLite connection per request. A distinct database was initialized for each arm/workload/round on the same local data volume. All used SQLite 3.54.1, the same compound primary key, WAL, synchronous FULL, foreign keys on, read-uncommitted off, a 1500 ms busy timeout, BEGIN IMMEDIATE for writes, and no application retry loop. SQLite supplies seat exclusivity in all three arms. There is no shared application queue. The host serializes requests from its own input stream. Supply another service process for an independent client. The one-shot CLI remains available. [Schema](../examples/reservations/schema.sql) · [Service and transaction code](../examples/reservations/service.py)

The six rounds cover all six arm orders and alternate which workload runs first. Each fresh host performs one cold booking and four discarded warm-ups before timing. Each round measures 12 pairs per workload. Low-load peers book distinct free seats sequentially. Hot peers send both requests for the same free seat before either result is awaited. Reader threads timestamp each reply independently. The database oracle and stats checks run outside steady timing. Throughput divides total counts by summed steady intervals; p95 uses nearest rank. Cold latency has 24 samples per arm. There were 96 warm-up decisions per arm. Steady-state latency measures bookings and their competitors; cancellation was exercised in warm-up, reuse and failure checks. [Workload and analysis design](../benchmarks/reservation_runtime/design.md)

All 72 hot pairs per arm had overlapping client requests. Measured waits intersected the peer's held writer in 72/72 spawn pairs, 56/72 reuse pairs and 53/72 Python pairs. The shorter transactions change how often contenders actually wait. None of the low-load pairs overlapped. The correctness trial separately held a third SQLite writer until both processes reached BEGIN IMMEDIATE. The spawn control adds readiness/result frames and optional timing to the original spawn-per-call design. All timing arms enable instrumentation; detailed tracing is confined to the correctness checks. These figures come from a single 12-logical-CPU Apple M6 running macOS 27.2.1 ARM64, CPython 3.15.2 and Node 26.13.1. CPU brand was read separately with sysctl. Storage, scheduler, caches and background activity can change the relative ordering of the two fast arms. [Environment, order and source digests](../benchmarks/reservation_runtime/recorded/metadata.json)

## Ownership and failure evidence

The worker acknowledges a successful module and instance creation, and counts calls executed by that instance. The service verifies the worker PID, per-instance sequence and decision acknowledgement. In each measured reuse cell both service processes had distinct worker PIDs. Every worker retained its PID and instance from 5 through 17 decisions. The spawn control reported 17 starts and 17 loads per peer over those same decisions. In a separate booking/cancellation sequence, three calls produced one start/module/instance and three decisions for reuse, three starts/modules/instances for spawn, and three Python calls. EOF or the shutdown command closes the worker and reaps it. The service can report an error on a dead or unresponsive worker; a subsequent decision lazily creates a new one using the configured artifact path. Keep the artifact immutable for equivalent behavior across restarts.

The independent state machine checked replies against reopened ownership, including same-seat contention, independent seats/performances, loser cancellation, owner confirmation/rebooking and restart. All arms passed lock timeout and retry, statement abort, deferred commit failure and duplicate insertion checks. For reuse, the grader stopped the warmed child, sent a booking, observed the policy call inside the transaction and independently confirmed the open SQLite writer. Killing the child at that point led to `policy_error` and rollback. In a second trial the unresponsive worker timed out after about five seconds. Each failure left no new hold, the other host could book the failed seat immediately, and the original host completed two further decisions on one replacement instance. All hosts and owned workers shut down. The grader recorded 33, 44 and 33 observations for spawn, reuse and Python. The extra eleven concern worker failure/recovery. [Correctness observations and diagnostics](../benchmarks/reservation_runtime/recorded/correctness.json) · [Correctness driver](../benchmarks/reservation_runtime/correctness.py)

## Offline replay

Start from a full checkout containing the baseline. Supply a cached Rust toolchain and Cargo dependencies, CPython 3.11+ with SQLite, Node and installed Pyright 1.1.408. The clean reviewer checkout includes the offline tools under the paths below. On another machine select your local Cargo and Pyright executables. Run on a local filesystem with SQLite WAL support and choose a new output directory. The failure checks use POSIX pipes, process groups and signals. No model, network service or production environment is required.

```sh
C=./target/runtime-tools/bin/cargo
P=./target/runtime-tools/node_modules/.bin/pyright
"$C" build --locked --offline --target-dir ./target/review-build
B="$PWD/target/review-build/debug/ainpl"
R="$PWD/target/runtime-review"
python3 -B benchmarks/reservation_runtime/verify.py --binary "$B" --pyright "$P" --out "$R"
```

The command verifies source parity, builds and checks the artifact identity, runs real Pyright, grades failure and race behavior and reruns all six timing rounds. It checks the original and new raw timing files independently. The new directory contains the actual DBs, timing data, process observations and checker results. Recorded correctness paths replace the original scratch prefix with `trial/`. To audit a completed run without repeating the benchmark, run `python3 -B benchmarks/reservation_runtime/audit.py "$R/timing"`. Throughput and winner identities may vary; the replay requires the documented ownership, result mix and runtime counter evidence. [Replay entry point](../benchmarks/reservation_runtime/verify.py)
