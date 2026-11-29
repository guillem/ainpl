#!/usr/bin/env python3
"""Run four paired blocks of offline model inference against the discovery harness."""

import argparse
import datetime
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time

from driver import SETTINGS, request

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ARMS = ["python-text", "python-semantic", "ainpl-text", "ainpl-semantic"]
SEEDS = [19, 37, 61, 89]
MODEL_SHA256 = "1d9614638d18024d0fbb36575a15f1302a3adf044df10345688ec4f6e1c4ff32"


def sha256(file):
    checksum = hashlib.sha256()
    with open(file, "rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def dump(file, value):
    file.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def wait_ready(endpoint, server):
    for _ in range(240):
        if server.poll() is not None:
            raise RuntimeError("Model server exited during startup; see server.log")
        try:
            if request(endpoint, "/health", timeout=1).get("status") == "ok":
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.25)
    raise TimeoutError("Local model server did not become ready")


def trials(environment, out, endpoint, snapshot, binary, mode):
    for index, seed in enumerate(SEEDS):
        for position, arm in enumerate(ARMS[index:] + ARMS[:index]):
            trial_id = f"{mode}-{index + 1}-{position + 1}-{arm}"
            events = out / f"{trial_id}.model.jsonl"
            cmd = [sys.executable, "-B", str(snapshot / "benchmarks/discovery.py"), "--binary",
                   str(binary), "--driver", str(snapshot / "benchmarks/pilot/driver.py"),
                   "--arms", arm, "--seeds", str(seed), "--sizes", "12", "--fanouts", "2",
                   "--max-calls", str(SETTINGS["call_limit"]), "--driver-timeout",
                   str(SETTINGS["trial_seconds"] + 10), "--temp-dir", str(out / "scratch"),
                   "--trace", str(out / f"{trial_id}.wire.jsonl")]
            env = dict(environment, AINPL_PILOT_SOCKET=str(endpoint), AINPL_PILOT_SEED=str(seed),
                       AINPL_PILOT_EVENTS=str(events), AINPL_PILOT_FORMAT=mode)
            result = subprocess.run(cmd, env=env, capture_output=True, text=True,
                                    timeout=SETTINGS["trial_seconds"] + 60)
            if result.returncode not in (0, 1) or not result.stdout.strip():
                raise RuntimeError(f"Trial infrastructure failure: {trial_id}: {result.stderr}")
            row = json.loads(result.stdout)
            records = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()]
            end = records[-1]
            if end["event"] != "end" or end["usage"] != row.get("driver_reported_usage"):
                raise RuntimeError(f"Incomplete token accounting: {trial_id}")
            is_deadline = (end["reason"] == "inference_error" and any(
                event["event"] == "inference_error" and event["detail"] in ("timed out", "trial deadline")
                for event in records))
            if end["reason"] in ("inference_error", "token_count_mismatch") and not is_deadline:
                raise RuntimeError(f"Inference infrastructure failure: {trial_id}: {end}")
            turns = [record for record in records if record["event"] == "turn"]
            row.update(block=index + 1, position=position + 1, model_seed=seed, output_format=mode,
                       model_turns=len(turns), termination="time_limit" if is_deadline else end["reason"],
                       usage_complete=not is_deadline,
                       model_trace_sha256=sha256(events),
                       wire_trace_sha256=sha256(out / f"{trial_id}.wire.jsonl"))
            with (out / "results.jsonl").open("a", encoding="utf-8") as rows:
                print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), file=rows)
            print(f"{trial_id} success={row['success']} turns={len(turns)} {end['reason']} {end['usage']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path, help="pinned local Qwen GGUF")
    parser.add_argument("--output-dir", required=True, type=Path, help="new directory for logs and scratch")
    parser.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    parser.add_argument("--server", default="llama-server")
    args = parser.parse_args()
    if sha256(args.model) != MODEL_SHA256:
        parser.error("model differs from the published pilot digest")
    out = args.output_dir.resolve()
    endpoint = out / "llama.sock"
    if len(os.fsencode(endpoint)) > 102:
        parser.error("choose a shorter output directory for the Unix socket")
    server_binary = shutil.which(args.server)
    if server_binary is None:
        parser.error("llama-server not found")
    out.mkdir(parents=True, exist_ok=False)
    scratch = out / "scratch"
    scratch.mkdir()
    environment = dict(os.environ, TMPDIR=str(scratch), HF_HOME=str(out / "hf-cache"),
                       XDG_CACHE_HOME=str(out / "cache"), PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1")
    flags = ["--offline", "--no-ui", "--device", "none", "-ngl", "0", "-t", "6", "-tb", "6",
             "-np", "1", "-c", str(SETTINGS["context"]), "--cache-ram", "0"]
    server_version = subprocess.check_output([server_binary, "--version"], stderr=subprocess.STDOUT,
                                             text=True, env=environment).strip()
    sources = [ROOT / "benchmarks" / name for name in
               ("discovery.py", "discovery_project.py", "adapters.py", "run.py", "fixtures.py",
                "pilot/driver.py", "pilot/run.py")]
    snapshot = out / "snapshot"
    for source in sources:
        dest = snapshot / source.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
    binary = snapshot / "ainpl"
    shutil.copy2(args.binary, binary)
    dump(out / "metadata.json", {
        "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "model_repo": "Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF",
        "model_revision": "ebb2015119c907b064c512bf053e945850b5875f",
        "model_file": "qwen2.5-coder-0.5b-instruct-q4_k_m.gguf",
        "model_sha256": MODEL_SHA256, "server_version": server_version, "server_flags": flags,
        "platform": platform.platform(), "machine": platform.machine(),
        "python_version": platform.python_version(), "binary_sha256": sha256(binary),
        "inputs_sha256": {str(p.relative_to(ROOT)): sha256(snapshot / p.relative_to(ROOT)) for p in sources},
        "settings": SETTINGS, "seeds": SEEDS, "arms": ARMS, "noise": 12, "fanout": 2,
        "output_formats": ["json", "schema"],
    })
    with (out / "server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen([server_binary, "-m", str(args.model.resolve()),
                                   "--host", str(endpoint), *flags], env=environment,
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            wait_ready(endpoint, server)
            for mode in ("json", "schema"):
                trials(environment, out, endpoint, snapshot, binary, mode)
            with (out / "transcripts.jsonl.gz").open("wb") as raw:
                with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as archive:
                    for path in sorted((*out.glob("*.model.jsonl"), *out.glob("*.wire.jsonl"))):
                        record = {"trace": path.name, "events": [
                            json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]}
                        archive.write((json.dumps(record, ensure_ascii=False) + "\n").encode())
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    main()
