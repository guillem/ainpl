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
