#!/usr/bin/env python3
"""Relay a fresh discovery trial to llama.cpp over a local Unix socket."""

import http.client
import json
import os
import socket
import sys
import time

SETTINGS = {
    "context": 4096, "input_budget": 24000, "output_budget": 2048,
    "turn_limit": 16, "call_limit": 12, "trial_seconds": 60, "max_new_tokens": 192,
    "temperature": 0.2, "top_p": 0.95, "top_k": 40,
}
INSTRUCTIONS = (
    "You are the developer for this task. You can inspect and change the provided "
    "repository only with its listed tools. Each assistant reply must be exactly one "
    "JSON action with an op field and named arguments at the top level. Tool results "
    "will follow. Use actual handles found in the repository. When you have completed "
    "the edit, send finish with the affected direct callers requested by the task. "
    "A text arm uses file paths and a semantic arm uses symbol IDs. "
    "You have at most 12 tool calls. Do not include prose."
)


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def response_format(envelope, mode):
    if mode == "json":
        return {"type": "json_object"}
    alternatives = []
    for description in envelope["tools"]:
        operation, fields = description.split("(", 1)
        names = fields.split(")", 1)[0].split(",")
        properties = {"op": {"const": operation}}
        for name in names:
            properties[name] = ({"type": "array", "items": {"type": "string"}} if name == "affected"
                                else {"type": "string"})
        alternatives.append({"type": "object", "properties": properties,
                             "required": list(properties), "additionalProperties": False})
    return {"type": "json_schema", "json_schema": {
        "name": "action", "strict": True, "schema": {"oneOf": alternatives}}}


class LocalConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def request(socket_path, route, payload=None, timeout=60):
    connection = LocalConnection(socket_path, timeout)
    try:
        connection.request("GET" if payload is None else "POST", route,
                           None if payload is None else compact(payload).encode(),
                           {"Content-Type": "application/json"})
        reply = connection.getresponse()
        data = json.loads(reply.read())
        if reply.status != 200:
            raise ValueError(f"{route} returned {reply.status}: {data}")
        return data
    finally:
        connection.close()


def run():
    endpoint = os.environ["AINPL_PILOT_SOCKET"]
    seed = int(os.environ["AINPL_PILOT_SEED"])
    envelope = json.loads(sys.stdin.readline())
    format_spec = response_format(envelope, os.environ["AINPL_PILOT_FORMAT"])
    messages = [{"role": "system", "content": INSTRUCTIONS},
                {"role": "user", "content": compact(envelope)}]
    deadline = time.monotonic() + SETTINGS["trial_seconds"]
    inputs = outputs = calls = 0
    affected = []
    reason = "turn_limit"
    with open(os.environ["AINPL_PILOT_EVENTS"], "x", encoding="utf-8") as events:
        def log(**row):
            print(compact(row), file=events, flush=True)

        def local(route, payload):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("trial deadline")
            return request(endpoint, route, payload, timeout=remaining)

        log(event="start", system=INSTRUCTIONS, envelope=envelope, seed=seed,
            response_format=format_spec)
        for turn in range(SETTINGS["turn_limit"]):
            try:
                template = local("/apply-template", {"messages": messages})["prompt"]
                tokens = local("/tokenize", {"content": template, "add_special": False,
                                              "parse_special": True})["tokens"]
                if inputs + len(tokens) > SETTINGS["input_budget"]:
                    reason = "input_budget"
                    break
                available = min(SETTINGS["max_new_tokens"], SETTINGS["output_budget"] - outputs,
                                SETTINGS["context"] - len(tokens) - 1)
                if available < 1:
                    reason = "output_or_context_budget"
                    break
                response = local("/v1/chat/completions", {
                    "model": "local", "messages": messages, "max_tokens": available,
                    "temperature": SETTINGS["temperature"], "top_p": SETTINGS["top_p"],
                    "top_k": SETTINGS["top_k"], "seed": seed + turn, "cache_prompt": False,
                    "response_format": format_spec,
                })
            except (OSError, ValueError, http.client.HTTPException) as exc:
                reason = "inference_error"
                log(event="inference_error", detail=str(exc))
                break
            usage = response["usage"]
            inputs += usage["prompt_tokens"]
            outputs += usage["completion_tokens"]
            choice = response["choices"][0]
            content = choice["message"]["content"]
            log(event="turn", turn=turn+1, usage=usage, raw=content,
                finish_reason=choice["finish_reason"], preflight_tokens=len(tokens))
            if usage["prompt_tokens"] != len(tokens):
                reason = "token_count_mismatch"
                break
            messages.append({"role": "assistant", "content": content})
            try:
                action = json.loads(content)
                if not isinstance(action, dict) or not isinstance(action.get("op"), str):
                    raise ValueError("Expected one JSON object with a string op.")
            except ValueError:
                messages.append({"role": "user", "content": "Invalid action. Return one JSON object with op and named arguments."})
                continue
            if action["op"] == "finish":
                affected = action.get("affected", [])
                reason = "model_finish"
                break
            if calls == SETTINGS["call_limit"]:
                reason = "call_limit"
                break
            # The discovery harness owns the allowlisted operations, artifact access and grading.
            calls += 1
            print(compact(action), flush=True)
            reply = json.loads(sys.stdin.readline())
            log(event="tool", action=action, reply=reply)
            messages.append({"role": "user", "content": compact(reply)})
        usage = {"input_tokens": inputs, "output_tokens": outputs}
        log(event="end", reason=reason, usage=usage, calls=calls, affected=affected)
        print(compact({"op": "finish", "affected": affected, "usage": usage}), flush=True)


if __name__ == "__main__":
    run()
