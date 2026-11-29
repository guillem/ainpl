#!/usr/bin/env python3
"""Compare Pyright over LSP and editable AINPL projections on the existing discovery fixture."""

import argparse
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlparse

from adapters import wire
from discovery import PROMPT, changed_cap, envelope
from discovery_project import Fixture, Project, grade
from discovery_projection import CompactProject, reference as compact_reference
from run import ROOT, external, measure


class LspClient:
    def __init__(self, executable, project_root):
        self.root = project_root.resolve()
        self.proc = subprocess.Popen([executable, "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, cwd=self.root)
        self.replies = queue.Queue()
        self.sent = 0
        self.received = 0
        self.methods = Counter()
        self.sequence = 0
        self.server_banner = None
        self.reader = threading.Thread(target=self._read_frames, daemon=True)
        self.reader.start()

    def _read_frames(self):
        try:
            while True:
                headers = {}
                while True:
                    line = self.proc.stdout.readline()
                    if not line:
                        raise EOFError("language server closed its stdout")
                    if line == b"\r\n":
                        break
                    name, value = line.decode("ascii").split(":", 1)
                    headers[name.lower()] = value.strip()
                    self.received += len(line)
                length = int(headers["content-length"])
                body = self.proc.stdout.read(length)
                if len(body) != length:
                    raise EOFError("truncated language server response")
                self.received += 2 + len(body)
                message = json.loads(body)
                if message.get("method") == "window/logMessage":
                    banner = message["params"]["message"]
                    if "language server" in banner and banner.endswith(" starting"):
                        self.server_banner = banner
                self.replies.put(message)
        except (ValueError, EOFError, OSError, KeyError) as exc:
            self.replies.put(exc)

    def send(self, message):
        data = wire({"jsonrpc": "2.0", **message}).encode("utf-8")
        frame = f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data
        self.proc.stdin.write(frame)
        self.proc.stdin.flush()
        self.sent += len(frame)

    def notify(self, method, params=None):
        self.send({"method": method, "params": params})

    def request(self, method, params=None):
        self.sequence += 1
        self.methods[method] += 1
        self.send({"method": method, "id": self.sequence, "params": params})
        timeout = time.monotonic() + 25
        while True:
            try:
                message = self.replies.get(timeout=max(0, timeout - time.monotonic()))
            except queue.Empty:
                raise TimeoutError(f"language server timed out during {method}") from None
            if isinstance(message, Exception):
                raise message
            if "id" in message and "method" in message:
                if message["method"] == "workspace/configuration":
                    result = [None for _ in message["params"]["items"]]
                elif message["method"] == "workspace/workspaceFolders":
                    result = [{"name": "discounts", "uri": self.root.as_uri()}]
                else:
                    self.send({"id": message["id"], "error": {"code": -32601, "message": "Unsupported request"}})
                    continue
                self.send({"id": message["id"], "result": result})
            elif message.get("id") == self.sequence:
                if "error" in message:
                    raise ValueError(f"{method} failed: {message['error']}")
                return message.get("result")

    def start(self, file_paths):
        result = self.request("initialize", {"processId": None, "rootUri": self.root.as_uri(),
                                             "capabilities": {"workspace": {"symbol": {}}},
                                             "workspaceFolders": [{"name": "discounts", "uri": self.root.as_uri()}]})
        caps = result["capabilities"]
        if not caps.get("workspaceSymbolProvider") or not caps.get("callHierarchyProvider"):
            raise ValueError("server must support workspace symbols and call hierarchy")
        self.notify("initialized", {})
        self.notify("workspace/didChangeConfiguration", {"settings": {"python": {"analysis": {"diagnosticMode": "workspace"}}}})
        # A successful initialize response precedes Pyright's background indexing.
        # Wait for analysis of every authored source, independently of the target.
        pending = {(self.root / path).as_uri() for path in file_paths}
        end = time.monotonic() + 25
        while pending:
            try:
                message = self.replies.get(timeout=max(0, end - time.monotonic()))
            except queue.Empty:
                raise TimeoutError(f"workspace indexing timed out with {len(pending)} pending files") from None
            if isinstance(message, Exception):
                raise message
            if message.get("method") == "textDocument/publishDiagnostics":
                pending.discard(message["params"]["uri"])

    def close(self, orderly=True):
        try:
            if self.proc.poll() is None:
                if orderly:
                    self.request("shutdown")
                    self.notify("exit")
                else:
                    self.proc.terminate()
        finally:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.reader.join(timeout=1)
            self.proc.stdout.close()


class WorkspaceTools:
    def __init__(self, project, server):
        self.project = project
        self.client = LspClient(server, project.files)
        self.versions = {}

    def location(self, uri, position):
        if urlparse(uri).scheme != "file":
            raise ValueError("server returned a non-file URI")
        path = Path(unquote(urlparse(uri).path)).resolve().relative_to(self.client.root).as_posix()
        if path not in self.project.by_path:
            raise ValueError("server returned a location outside the fixture")
        return {"file": path, "line": position["line"], "character": position["character"]}

    def open(self, file):
        content = self.project.source(file)
        uri = (self.client.root / file).as_uri()
        if file not in self.versions:
            self.versions[file] = 1
            self.client.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": "python",
                                                                      "version": 1, "text": content}})
        return uri, content

    def apply(self, action):
        op = action["op"]
        if op == "search_symbols":
            hits = self.client.request("workspace/symbol", {"query": action["query"]})
            found = [{"name": s["name"], **self.location(s["location"]["uri"], s["location"]["range"]["start"])}
                     for s in hits or [] if s["kind"] == 12]
            return sorted(found, key=lambda hit: hit["file"])
        loc = action.get("location", {})
        if op in ("callees", "callers"):
            uri, _ = self.open(loc["file"])
            position = {"line": loc["line"], "character": loc["character"]}
            items = self.client.request("textDocument/prepareCallHierarchy", {"textDocument": {"uri": uri},
                                                                              "position": position})
            if not items:
                raise ValueError("server found no callable at the supplied location")
            method, direction = ("outgoingCalls", "to") if op == "callees" else ("incomingCalls", "from")
            found = []
            for item in items:
                calls = self.client.request("callHierarchy/" + method, {"item": item})
                for call in calls or []:
                    target = call[direction]
                    found.append({"name": target["name"], **self.location(target["uri"], target["selectionRange"]["start"])})
            return sorted(found, key=lambda hit: hit["file"])
        if op == "read":
            return self.open(action["file"])[1]
        if op == "edit":
            file = action["file"]
            uri, _ = self.open(file)
            self.project.apply(action)
            self.versions[file] += 1
            self.client.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": self.versions[file]},
                                                        "contentChanges": [{"text": self.project.source(file)}]})
            return True
        raise ValueError("unknown tool operation")


def reference(channel):
    hits = (yield {"op": "search_symbols", "query": "quote"})["result"]
    (anchor,) = [s for s in hits if s["name"] == channel + "_quote"]
    (policy,) = (yield {"op": "callees", "location": anchor})["result"]
    callers = (yield {"op": "callers", "location": policy})["result"]
    source = (yield {"op": "read", "file": policy["file"]})["result"]
    body = re.search(r"^    result = (.+)$", source, re.MULTILINE).group(1)
    yield {"op": "edit", "file": policy["file"], "old": body, "new": changed_cap(body)}
    yield {"op": "finish", "affected": sorted({s["file"] for s in callers})}


def trial(args, arm, seed, noise, fanout, trace):
    use_lsp = arm == "python-lsp"
    fixture = Fixture(seed, noise, fanout, use_lsp)
    prompt = {"protocol": "discount-discovery-lsp-v1", "arm": "python-lsp", "prompt": PROMPT,
              "language": "Python policy bodies are integer expressions with min, max and conditionals.",
              "tools": ["search_symbols(query) returns {name,file,line,character}",
                        "callees(location) and callers(location) return functions at zero-based LSP positions",
                        "read(file) returns source text", "edit(file,old,new) replaces one unique substring", "finish(affected)"],
              "handles": "project file paths"}
    if not use_lsp:
        prompt = {**envelope("ainpl-text"), "arm": arm}
    messages = [("prompt", prompt)]
    row = {"arm": arm, "seed": seed, "unrelated_functions": noise, "wholesale_callers": fanout,
           "driver": Path(args.driver).name if args.driver else args.baseline, "tool_calls": 0, "tool_errors": 0}
    with tempfile.TemporaryDirectory(prefix="ainpl-discovery-compare-", dir=args.temp_dir) as scratch:
        project = (Project("python-text", Path(scratch), None, fixture) if use_lsp else
                   CompactProject(Path(scratch), args.binary, fixture))
        start = time.monotonic()
        tools = WorkspaceTools(project, args.server) if use_lsp else project
        if use_lsp:
            try:
                tools.client.start(project.by_path)
            except BaseException:
                tools.client.close(orderly=False)
                raise
            row["initialize_ms"] = round(1000 * (time.monotonic() - start), 2)
        if args.driver:
            steps = external(args.driver, prompt, args.driver_timeout)
        elif args.baseline == "unchanged":
            steps = iter([{"op": "finish", "affected": []}])
        else:
            channel = "checkout" if args.baseline == "wrong-target" else "wholesale"
            steps = reference(channel) if use_lsp else compact_reference(channel)
        stage = time.monotonic()
        try:
            action = next(steps)
            while True:
                messages.append(("action", action))
                if action["op"] == "finish":
                    break
                if row["tool_calls"] >= args.max_calls:
                    raise ValueError("tool call budget exhausted")
                row["tool_calls"] += 1
                try:
                    response = {"ok": True, "result": tools.apply(action)}
                except (KeyError, ValueError, TypeError, SyntaxError, OSError) as exc:
                    if not args.driver:
                        raise
                    response = {"ok": False, "error": str(exc)}
                    row["tool_errors"] += 1
                messages.append(("response", response))
                action = steps.send(response)
            row["interaction_ms"] = round(1000 * (time.monotonic() - stage), 2)
            row.update(grade(project, action.get("affected")))
            if args.driver and isinstance(action.get("usage"), dict):
                row["driver_reported_usage"] = action["usage"]
        except (KeyError, ValueError, TypeError, SyntaxError, OSError, StopIteration) as exc:
            if not args.driver:
                raise
            row.update(success=False, error=str(exc))
        finally:
            if hasattr(steps, "close"):
                steps.close()
            if use_lsp:
                tools.client.close()
        if use_lsp:
            row["lsp_methods"] = dict(tools.client.methods)
            row["server_banner"] = tools.client.server_banner
            row["lsp_sent_bytes"] = tools.client.sent
            row["lsp_received_bytes"] = tools.client.received
    if trace:
        for direction, message in messages:
            print(wire({"arm": arm, "seed": seed, "unrelated_functions": noise, "wholesale_callers": fanout,
                        "direction": direction, "message": message}), file=trace)
    row["wire_bytes"] = {side: sum(measure(obj) for tag, obj in messages if tag == side)
                         for side in ("prompt", "action", "response")}
    if args.tokenizer:
        payload = [wire(obj) + "\n" for _, obj in messages]
        result = subprocess.run([args.tokenizer], input=wire(payload), text=True, capture_output=True, check=True, timeout=60)
        counts = json.loads(result.stdout)
        if len(counts) != len(messages) or any(type(n) is not int or n < 0 for n in counts):
            raise ValueError("invalid counts from tokenizer")
        row["once_encoded_wire_tokens"] = {side: sum(n for (tag, _), n in zip(messages, counts) if tag == side)
                                          for side in ("prompt", "action", "response")}
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", nargs="+", choices=("python-lsp", "ainpl-projection"),
                        default=("python-lsp", "ainpl-projection"))
    parser.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    parser.add_argument("--server", default=shutil.which("pyright-langserver"), help="installed pyright-langserver executable")
    parser.add_argument("--seeds", nargs="+", type=int, default=[19, 41])
    parser.add_argument("--sizes", nargs="+", type=int, default=[0, 32])
    parser.add_argument("--fanouts", nargs="+", type=int, default=[1, 8])
    drivers = parser.add_mutually_exclusive_group()
    drivers.add_argument("--driver", help="local JSONL participant executable")
    drivers.add_argument("--baseline", choices=["reference", "wrong-target", "unchanged"], default="reference")
    parser.add_argument("--driver-timeout", type=float, default=120)
    parser.add_argument("--max-calls", type=int, default=32)
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--tokenizer")
    parser.add_argument("--temp-dir", type=Path)
    args = parser.parse_args()
    if "python-lsp" in args.arms and not args.server:
        parser.error("pass --server, or install pyright-langserver as documented in docs/lsp.md")
    if args.server:
        args.server = str(Path(args.server).resolve())
    args.binary = args.binary.resolve()
    if min(args.sizes) < 0 or min(args.fanouts) < 1 or args.max_calls < 0 or args.driver_timeout <= 0:
        parser.error("counts and call budget must be nonnegative, and fan-outs and timeout positive")
    success = True
    trace = args.trace.open("w", encoding="utf-8") if args.trace else None
    try:
        for seed in args.seeds:
            for size in args.sizes:
                for fanout in args.fanouts:
                    for arm in args.arms:
                        row = trial(args, arm, seed, size, fanout, trace)
                        print(wire(row), flush=True)
                        if args.driver or args.baseline == "reference":
                            success = success and row["success"]
                        else:
                            checks = row["checks"]
                            success = success and not row["success"] and not checks["wholesale_behavior"]
                            if args.baseline == "wrong-target":
                                success = success and not checks["checkout_behavior"] and checks["refund_behavior"]
                            success = success and row["changed_entity_count"] == int(args.baseline == "wrong-target")
    finally:
        if trace:
            trace.close()
    return int(not success)


if __name__ == "__main__":
    sys.exit(main())
