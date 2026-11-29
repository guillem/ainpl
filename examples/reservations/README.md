# Seat reservations

The local service identifies a seat by its performance and seat number. Each command opens a new connection to the supplied SQLite file. Use an empty directory or initialize a new file. Customer numbers are trusted caller input in this local demonstration.

```sh
cargo build --locked --offline
python3 -B examples/reservations/build.py
python3 -B examples/reservations/service.py --arm ainpl --db seats.db init
python3 -B examples/reservations/service.py --arm ainpl --db seats.db book 12 21 101
python3 -B examples/reservations/service.py --arm ainpl --db seats.db book 12 21 202
python3 -B examples/reservations/service.py --arm ainpl --db seats.db show 12 21
python3 -B examples/reservations/service.py --arm ainpl --db seats.db cancel 12 21 101 --confirm
```

The two bookings return `{"status":"booked","owner":101}` and `{"status":"conflict","owner":101}`. A confirmed owner cancellation returns `{"status":"cancelled","owner":null}`. Use `--arm python` to run the equivalent Python application. The AINPL arm uses Node to execute the compiled Wasm in `target/reservations/policy.wasm`. Use `--wasm PATH` before the command to select another build. The service requires Python 3.11+ with SQLite and a local filesystem that supports SQLite WAL locking. There is no network listener.

A `busy` reply (exit 75) means SQLite could not obtain the required lock within the configured wait. Retry the command or query `show`. A storage or policy failure (exit 1) never reports a successful booking. After a lost reply, `show` observes the current owner. A retry by that owner reports `already_booked`. Requests have no historical idempotency token, so interleaved cancellations and rebookings can change the answer.

The application functions classify insert results, compare owners and decide whether cancellation may proceed. The shared Python host handles the connection, transaction, conditional delete and wire response, and SQLite enforces the unique (performance, seat) key. [Contract and initial/final cancellation rules](contract.md) · [Review and concurrent replay](../../docs/seat-reservation-review.md)

## Reuse one Wasm instance across requests

Start a JSONL service for a client session. Each input line is a command array with integer IDs. The service emits a ready handshake, then one response per line. Use two service processes pointing at the same database for two independently scheduled clients. Each request opens and closes its own SQLite connection.

```sh
python3 -B examples/reservations/service.py --arm ainpl --db seats.db serve <<'REQUESTS'
["init"]
["book",12,21,101]
["cancel",12,21,101,"--confirm"]
{"op":"stats"}
{"op":"shutdown"}
REQUESTS
```

The first decision starts a Node child and instantiates the Wasm. Further bookings and cancellations in that session call the same instance. The stats response reports worker PID, acknowledged module and instance creations, and completed policy decisions. End of input or shutdown closes the child. A missing, stopped or failed worker can cause a policy error; the transaction rolls back and the next decision can start a new worker. A restarted host has fresh counters. One-shot commands remain available.

Use `--arm ainpl-spawn` on the same interface for a fresh Node process and Wasm instance per decision. Use `--arm python` for the in-process application. With `--metrics`, each JSONL response includes monotonic timing fields for policy execution, the complete adapter call and the SQLite write transaction. Domain and operational replies use the same status and owner values as the one-shot CLI, with its exit code carried in the `exit` field. [Review and benchmark](../../docs/reservation-runtime-review.md)

## Run Wasm inside the Python service

Select `--arm ainpl-embedded` to execute the same compiled policy in a Wasmtime instance owned by the service process. To provision the native runtime, choose a local tools directory outside the source tree. The lock file pins the wheel hashes for macOS and glibc Linux on ARM64 and x86-64. Download the matching wheel once. The install and subsequent runs can use the local wheelhouse offline.

```sh
D="$PWD/target/embedded-tools"
python3 -m venv "$D/venv"
PY="$D/venv/bin/python"
"$PY" -m pip download --only-binary=:all: --require-hashes \
  -r examples/reservations/requirements-embedded.txt -d "$D/wheels"
"$PY" -m pip install --no-index --find-links "$D/wheels" --only-binary=:all: \
  --require-hashes -r examples/reservations/requirements-embedded.txt
cargo build --locked --offline
"$PY" -B examples/reservations/build.py
"$PY" -B examples/reservations/service.py --arm ainpl-embedded --db seats.db serve <<'REQUESTS'
["init"]
["book",12,21,101]
["cancel",12,21,101,"--confirm"]
{"op":"stats"}
{"op":"shutdown"}
REQUESTS
```

The first policy decision pays for loading the bindings and native engine, compiling the module and creating the instance inside the SQLite write transaction. Later decisions use that session’s loaded instance. Independent service processes have independent instances. Keep the configured Wasm file stable across restarts. A Wasm trap becomes a policy error and the open transaction rolls back. A native process crash can take the service down; a client that loses its reply should query the persisted owner. Python and the Node-backed arms continue to run without installing the optional Wasmtime package. [Cold-start and contention review](../../docs/reservation-embedded-review.md)
