"""Run a reservation policy through its native application interface."""

from __future__ import annotations

from pathlib import Path
import subprocess


HERE = Path(__file__).resolve().parent
DEFAULT_WASM = HERE.parents[1] / "target" / "reservations" / "policy.wasm"


class PolicyError(Exception):
    """A policy could not produce a usable response."""


def evaluate(
    arm: str, wasm: Path | None, function: str, actor: int, owner: int, flag: bool
) -> int:
    if function not in ("book_result", "cancel_plan"):
        raise PolicyError(f"unknown policy function: {function}")
    if type(flag) is not bool or any(
        type(value) is not int or not -(2**31) <= value < 2**31
        for value in (actor, owner)
    ):
        raise PolicyError("policy requires two signed i32 values and one Boolean")

    if arm == "python":
        try:
            import python_policy

            if function == "book_result":
                result = python_policy.book_result(actor, owner, flag)
            else:
                result = python_policy.cancel_plan(actor, owner, flag)
        except Exception as exc:
            raise PolicyError(f"{function} failed") from exc
        if type(result) is not int:
            raise PolicyError(f"{function} returned a non-integer")
        return result

    if arm != "ainpl":
        raise PolicyError(f"unknown policy arm: {arm}")
    try:
        output = subprocess.check_output(
            ["node", str(HERE / "invoke.mjs"), str(wasm or DEFAULT_WASM),
             function, str(actor), str(owner), str(int(flag))],
            text=True, stderr=subprocess.PIPE, timeout=5,
        )
        return int(output)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise PolicyError(f"Wasm invocation of {function} failed") from exc
