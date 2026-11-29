"""Request-level state machine for grading. No dependency on either service."""

from __future__ import annotations

from typing import Optional


State = dict[tuple[int, int], int]


def reply(status: str, owner: Optional[int] = None) -> dict:
    return {"status": status, "owner": owner}


def transition(state: State, command: list, rule: str) -> tuple[State, dict]:
    after = state.copy()
    operation, performance, seat, *rest = command
    key = (performance, seat)
    owner = state.get(key)
    if operation == "show":
        return after, reply("free" if owner is None else "held", owner)
    actor = rest[0]
    if operation == "book":
        if owner is None:
            after[key] = actor
            return after, reply("booked", actor)
        return after, reply("already_booked" if owner == actor else "conflict", owner)
    if operation != "cancel":
        raise ValueError(f"unknown oracle command {command}")
    if owner is None:
        return after, reply("not_found")
    if actor != owner:
        return after, reply("forbidden", owner)
    if rule == "confirmed" and "--confirm" not in rest:
        return after, reply("confirmation_required", owner)
    del after[key]
    return after, reply("cancelled")


def rows(state: State) -> list:
    return [[*key, state[key]] for key in sorted(state)]
