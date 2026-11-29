"""One local reservation request, one SQLite connection, one JSON reply."""
import argparse
from contextlib import closing
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

from backend import PolicyError, evaluate

HERE = Path(__file__).resolve().parent
BUSY_MS = 1500
MAX_ID = 2**31 - 1
BOOK_STATUSES = {1: "booked", 2: "already_booked", 3: "conflict"}
CANCEL_STATUSES = {5: "not_found", 6: "forbidden", 7: "confirmation_required"}


@dataclass(frozen=True)
class Reply:
    status: str
    owner: int | None = None


def identifier(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_ID:
        raise argparse.ArgumentTypeError("expected a positive signed i32 identifier")
    return value


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--arm", choices=("python", "ainpl"), required=True)
    parser.add_argument("--wasm", type=Path, default=HERE.parents[1] / "target/reservations/policy.wasm")
    parser.add_argument("--trace", action="store_true", help="emit connection and transaction events to stderr")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    for name in ("book", "cancel", "show"):
        sub = commands.add_parser(name)
        sub.add_argument("performance", type=identifier)
        sub.add_argument("seat", type=identifier)
        if name != "show":
            sub.add_argument("customer", type=identifier)
        if name == "cancel":
            sub.add_argument("--confirm", action="store_true")
    return parser.parse_args()


def event(name: str, **fields: object) -> None:
    print(json.dumps(dict(event=name, pid=os.getpid(), at_ns=time.monotonic_ns(), **fields)),
          file=sys.stderr, flush=True)


def configure(db: sqlite3.Connection, path: Path, initializing: bool, trace: bool) -> None:
    db.execute(f"PRAGMA busy_timeout={BUSY_MS}")
    mode = db.execute("PRAGMA journal_mode=WAL" if initializing else "PRAGMA journal_mode").fetchone()[0]
    if mode != "wal":
        raise sqlite3.DatabaseError("expected an initialized WAL database")
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA read_uncommitted=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    if trace:
        event("connection", database=str(path), sqlite_version=sqlite3.sqlite_version,
              journal_mode=mode, synchronous=db.execute("PRAGMA synchronous").fetchone()[0],
              busy_timeout=db.execute("PRAGMA busy_timeout").fetchone()[0],
              read_uncommitted=db.execute("PRAGMA read_uncommitted").fetchone()[0])
        def on_statement(sql: str) -> None:
            if sql == "BEGIN IMMEDIATE":
                event("begin_immediate")
        db.set_trace_callback(on_statement)


def schema(db: sqlite3.Connection, initializing: bool) -> None:
    definition = (HERE / "schema.sql").read_text(encoding="utf-8").strip().removesuffix(";")
    row = db.execute("SELECT sql FROM sqlite_schema WHERE type='table' AND name='reservations'").fetchone()
    if row is None and initializing:
        db.execute(definition)
    elif row is None or row[0] != definition:
        raise sqlite3.DatabaseError("reservation schema missing or different")


def read_owner(db: sqlite3.Connection, key: tuple[int, int]) -> int | None:
    row = db.execute("SELECT owner FROM reservations WHERE performance=? AND seat=?", key).fetchone()
    if row is None:
        return None
    owner = row[0]
    if type(owner) is not int or not 1 <= owner <= MAX_ID:
        raise sqlite3.DatabaseError("stored owner outside application domain")
    return owner


def handle(db: sqlite3.Connection, args: argparse.Namespace) -> Reply:
    initializing = args.command == "init"
    db.execute("BEGIN" if args.command == "show" else "BEGIN IMMEDIATE")
    schema(db, initializing)
    if initializing:
        return Reply("ready")
    key = (args.performance, args.seat)
    if args.command == "show":
        owner = read_owner(db, key)
        return Reply("free" if owner is None else "held", owner)
    actor: int = args.customer
    if args.command == "book":
        write = db.execute("INSERT INTO reservations(performance,seat,owner) VALUES(?,?,?) "
                           "ON CONFLICT(performance,seat) DO NOTHING", (*key, actor))
        owner = read_owner(db, key)
        if write.rowcount not in (0, 1) or owner is None:
            raise sqlite3.DatabaseError("inconsistent insert outcome")
        code = evaluate(args.arm, args.wasm, "book_result", actor, owner, write.rowcount == 1)
        if code not in BOOK_STATUSES:
            raise PolicyError("unexpected booking decision")
        return Reply(BOOK_STATUSES[code], owner)
    owner = read_owner(db, key)
    code = evaluate(args.arm, args.wasm, "cancel_plan", actor, owner or 0, args.confirm)
    if code == 4:
        write = db.execute("DELETE FROM reservations WHERE performance=? AND seat=? AND owner=?", (*key, actor))
        if write.rowcount != 1:
            raise sqlite3.DatabaseError("guarded cancellation affected an unexpected number of rows")
        return Reply("cancelled")
    if code not in CANCEL_STATUSES:
        raise PolicyError("unexpected cancellation decision")
    return Reply(CANCEL_STATUSES[code], owner)


def request(args: argparse.Namespace) -> Reply:
    path = args.db.resolve()
    mode = "rwc" if args.command == "init" else "rw"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True,
                                 isolation_level=None, timeout=BUSY_MS / 1000)) as db:
        configure(db, path, args.command == "init", args.trace)
        reply = handle(db, args)
        # Closing with an active transaction rolls it back on any earlier exception.
        db.execute("COMMIT")
        return reply


def main() -> int:
    args = arguments()
    exit_code = 0
    try:
        reply = request(args)
    except sqlite3.Error as exc:
        primary = getattr(exc, "sqlite_errorcode", 0) & 0xff
        busy = primary in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        reply, exit_code = (Reply("busy"), 75) if busy else (Reply("storage_error"), 1)
        if args.trace:
            event("storage_failure", detail=str(exc), sqlite_code=primary)
    except OSError as exc:
        reply, exit_code = Reply("storage_error"), 1
        if args.trace:
            event("storage_failure", detail=str(exc))
    except PolicyError as exc:
        reply, exit_code = Reply("policy_error"), 1
        if args.trace:
            event("policy_failure", detail=str(exc))
    print(json.dumps({"status": reply.status, "owner": reply.owner}))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
