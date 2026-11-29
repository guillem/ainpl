"""Drive the public service over unbuffered pipes, one independent host per client."""
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

SERVICE = Path(__file__).resolve().parents[2] / "examples/reservations/service.py"


class Client:
    def __init__(self, arm, db, wasm, *, metrics=False, trace=False, binary=None):
        command = [sys.executable, "-B", str(binary or SERVICE), "--db", str(db),
                   "--arm", arm, "--wasm", str(wasm)]
        if metrics:
            command.append("--metrics")
        if trace:
            command.append("--trace")
        self.started_ns = time.monotonic_ns()
        self.proc = subprocess.Popen([*command, "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE if trace else None, bufsize=0,
                                     start_new_session=True)
        self.pid = self.proc.pid
        self.pending = {self.proc.stdout: bytearray(), self.proc.stderr: bytearray()}
        try:
            self.ready = self.recv()
            self.ready_ns = time.monotonic_ns()
            self.startup_ns = self.ready_ns - self.started_ns
            if self.ready.get("ready") is not True or self.ready["pid"] != self.pid:
                raise RuntimeError(f"invalid startup handshake: {self.ready}")
        except BaseException:
            self._stop()
            raise

    def _read(self, stream, deadline):
        if stream is None:
            raise RuntimeError("the client was started without tracing")
        buf = self.pending[stream]
        while b"\n" not in buf:
            if not select.select([stream], [], [], max(0, deadline - time.monotonic()))[0]:
                raise TimeoutError(f"service {self.pid} did not reply in time")
            data = os.read(stream.fileno(), 65536)
            if not data:
                raise EOFError(f"service {self.pid} closed its pipe (exit {self.proc.poll()})")
            buf.extend(data)
        line, _, rest = buf.partition(b"\n")
        self.pending[stream] = rest
        return json.loads(line)

    def send(self, command):
        self.proc.stdin.write(json.dumps(command, separators=(",", ":")).encode() + b"\n")

    def recv(self):
        return self._read(self.proc.stdout, time.monotonic() + 15)

    def call(self, command):
        self.send(command)
        return self.recv()

    def stats(self):
        return self.call({"op": "stats"})["stats"]

    def wait_event(self, name):
        limit = time.monotonic() + 10
        while True:
            value = self._read(self.proc.stderr, limit)
            if value.get("event") == name:
                return value

    def _stop(self):
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait(timeout=5)
        self._close_pipes()

    def _close_pipes(self):
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if stream is not None:
                stream.close()

    def close(self):
        if self.proc.stdin.closed:
            return
        try:
            if self.call({"op": "shutdown"}) != {"closed": True}:
                raise RuntimeError("service did not confirm shutdown")
            if self.proc.wait(timeout=8) != 0:
                raise RuntimeError("service exited unsuccessfully")
        except BaseException:
            self._stop()
            raise
        self._close_pipes()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
