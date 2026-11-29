"""Reservation policy runtimes for a single sequential service client."""

from __future__ import annotations

import json
import os
from pathlib import Path
import select
import subprocess
import time


HERE = Path(__file__).resolve().parent
DEFAULT_WASM = HERE.parents[1] / "target" / "reservations" / "policy.wasm"
TIMEOUT = 5.0
MAX_FRAME = 4096


class PolicyError(Exception):
    """A policy could not produce a usable response."""


class PolicyRuntime:
    """A host owns one runtime for its lifetime and evaluates one request at a time."""

    def __init__(self, arm: str, wasm: Path | None, metrics: bool = False):
        if arm not in ("ainpl", "ainpl-spawn", "ainpl-embedded", "python"):
            raise PolicyError(f"unknown policy arm: {arm}")
        self.arm = arm
        self.wasm = wasm or DEFAULT_WASM
        self.metrics = metrics
        self.last_compute_ns: int | None = None
        self._process: subprocess.Popen[bytes] | None = None
        self._embedded = None
        self._buffer = bytearray()
        self._starts = self._modules = self._instances = self._decisions = 0
        self._instance_decisions = 0

    def stats(self) -> dict[str, int | None]:
        p = self._process
        live = self.arm == "ainpl" and p is not None and p.poll() is None
        stats = {
            "starts": self._starts, "modules": self._modules, "instances": self._instances,
            "decisions": self._decisions, "worker_pid": p.pid if live and p else None,
            "instance_decisions": self._instance_decisions if live else None,
            "last_compute_ns": self.last_compute_ns,
        }
        if self.arm == "ainpl-embedded":
            stats["engine_pid"] = os.getpid() if self._embedded is not None else None
            stats["instance_decisions"] = self._instance_decisions if self._embedded is not None else None
        return stats

    def _stop(self, *, graceful: bool) -> None:
        p, self._process = self._process, None
        self._buffer.clear()
        self._instance_decisions = 0
        if p is None:
            return
        if p.stdin:
            p.stdin.close()  # Unbuffered. EOF terminates the worker's request loop.
        try:
            if graceful:
                try:
                    p.wait(timeout=0.5)
                    return
                except subprocess.TimeoutExpired:
                    pass
            p.kill()  # Also works when the child is stopped.
            p.wait(timeout=TIMEOUT)
        finally:
            if p.stdout:
                p.stdout.close()

    def close(self) -> None:
        if self._embedded is not None:
            self._embedded.close()
            self._embedded = None
        self._stop(graceful=True)

    def _embedded_wasm(self, name: str, actor: int, owner: int, flag: bool) -> int:
        try:
            if self._embedded is None:
                # Keep native library loading and compilation on the first policy call.
                from embedded import EmbeddedPolicy

                self._embedded = EmbeddedPolicy(self.wasm)
                self._modules += 1
                self._instances += 1
            result, self.last_compute_ns = self._embedded.decide(name, actor, owner, flag, self.metrics)
            self._instance_decisions += 1
            return result
        except Exception as exc:
            self.close()
            raise PolicyError(f"embedded Wasm {name} failed: {exc}") from exc

    def _frame(self, p: subprocess.Popen[bytes], deadline: float) -> dict:
        assert p.stdout is not None
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                value = json.loads(self._buffer[:newline])
                del self._buffer[:newline + 1]
                if not isinstance(value, dict):
                    raise PolicyError("invalid Wasm response")
                if value.get("event") == "failure":
                    raise PolicyError(f"Wasm failed: {value.get('detail')}")
                return value
            if len(self._buffer) >= MAX_FRAME:
                raise PolicyError("oversized Wasm response")
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([p.stdout], [], [], remaining)[0]:
                raise PolicyError("Wasm response timed out")
            chunk = os.read(p.stdout.fileno(), MAX_FRAME - len(self._buffer))
            if not chunk:
                raise PolicyError("Wasm response pipe closed")
            self._buffer.extend(chunk)

    def _wasm(self, name: str, actor: int, owner: int, flag: bool) -> int:
        single = self.arm == "ainpl-spawn"
        deadline = time.monotonic() + TIMEOUT
        try:
            p = self._process
            if p is None:
                args = ["node", str(HERE / "invoke.mjs"), "--once" if single else "--worker"]
                if self.metrics:
                    args.append("--metrics")
                args.append(str(self.wasm))
                if single:
                    args.extend([name, str(actor), str(owner), str(int(flag))])
                p = subprocess.Popen(args, stdin=subprocess.DEVNULL if single else subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                self._process = p
                self._starts += 1
                hello = self._frame(p, deadline)
                if hello != {"event": "ready", "pid": p.pid, "modules": 1, "instances": 1}:
                    raise PolicyError("invalid Wasm startup acknowledgement")
                self._modules += 1
                self._instances += 1
            seq = self._instance_decisions + 1
            if not single:
                assert p.stdin is not None
                # One small request in flight. The previous reply acknowledged its read.
                request = {"seq": seq, "name": name, "args": [actor, owner, int(flag)]}
                payload = json.dumps(request).encode("ascii") + b"\n"
                if p.stdin.write(payload) != len(payload):
                    raise PolicyError("incomplete Wasm request")
            response = self._frame(p, deadline)
            result = response.get("result")
            ns = response.get("compute_ns")
            if (response.get("event") != "result" or type(response.get("seq")) is not int
                    or response["seq"] != seq or type(response.get("decisions")) is not int
                    or response["decisions"] != seq or type(result) is not int
                    or (self.metrics and (type(ns) is not int or ns < 0))
                    or (not self.metrics and ns is not None)):
                raise PolicyError("invalid Wasm decision acknowledgement")
            if single:
                if p.wait(timeout=max(0.0, deadline - time.monotonic())) != 0:
                    raise PolicyError("Wasm process exited abnormally")
                self.close()
            else:
                self._instance_decisions = seq
            self.last_compute_ns = ns
            return result
        except (PolicyError, OSError, ValueError, subprocess.SubprocessError) as exc:
            self._stop(graceful=False)
            if isinstance(exc, PolicyError):
                raise
            raise PolicyError(f"Wasm invocation of {name} failed") from exc

    def evaluate(self, function: str, actor: int, owner: int, flag: bool) -> int:
        self.last_compute_ns = None
        if function not in ("book_result", "cancel_plan"):
            raise PolicyError(f"unknown policy function: {function}")
        if type(flag) is not bool or any(
            type(value) is not int or not -(2**31) <= value < 2**31
            for value in (actor, owner)
        ):
            raise PolicyError("policy requires two signed i32 values and one Boolean")

        if self.arm == "python":
            try:
                import python_policy

                policy = python_policy.book_result if function == "book_result" else python_policy.cancel_plan
                start = time.perf_counter_ns() if self.metrics else 0
                result = policy(actor, owner, flag)
                self.last_compute_ns = time.perf_counter_ns() - start if self.metrics else None
            except Exception as exc:
                raise PolicyError(f"{function} failed") from exc
            if type(result) is not int:
                raise PolicyError(f"{function} returned a non-integer")
        elif self.arm == "ainpl-embedded":
            result = self._embedded_wasm(function, actor, owner, flag)
        else:
            result = self._wasm(function, actor, owner, flag)
        self._decisions += 1
        return result


def evaluate(
    arm: str, wasm: Path | None, function: str, actor: int, owner: int, flag: bool
) -> int:
    """Original one-shot bridge, including fresh Node startup for the ainpl arm."""
    runtime = PolicyRuntime("ainpl-spawn" if arm == "ainpl" else arm, wasm)
    try:
        return runtime.evaluate(function, actor, owner, flag)
    finally:
        runtime.close()
