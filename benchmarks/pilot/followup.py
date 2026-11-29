#!/usr/bin/env python3
"""Repeat the action-schema trials on a 3B checkpoint using a frozen baseline run."""

import argparse
import datetime
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess

from run import ARMS, SEEDS, SETTINGS, dump, sha256, trials, wait_ready

MODEL_SHA256 = "724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7"
MODEL_REVISION = "f74adce6aa16316c625447af059dbebe4983757c"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-dir", required=True, type=Path,
                        help="completed run.py output with immutable snapshot and binary")
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--server", default="llama-server")
    args = parser.parse_args()
    baseline = args.baseline_dir.resolve()
    reference = json.loads((baseline / "metadata.json").read_text())
    source = baseline / "snapshot"
    if sha256(args.model) != MODEL_SHA256:
        parser.error("expected the pinned 3B Q4_K_M checkpoint")
    if SETTINGS != reference["settings"] or ARMS != reference["arms"] or SEEDS != reference["seeds"]:
        parser.error("pilot budgets or schedule changed")
    for name, expected in reference["inputs_sha256"].items():
        if sha256(source / name) != expected:
            parser.error(f"baseline snapshot digest mismatch at {name}")
    if sha256(source / "ainpl") != reference["binary_sha256"]:
        parser.error("baseline AINPL executable differs from recorded digest")
    out = args.output_dir.resolve()
    endpoint = out / "llama.sock"
    if len(os.fsencode(endpoint)) > 102:
        parser.error("choose a shorter output-directory name for the Unix socket")
    out.mkdir(parents=True, exist_ok=False)
    scratch = out / "scratch"
    scratch.mkdir()
    env = dict(os.environ, TMPDIR=str(scratch), HF_HOME=str(out / "hf-cache"),
               XDG_CACHE_HOME=str(out / "cache"), PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1")
    server = shutil.which(args.server)
    if not server:
        parser.error("llama-server unavailable")
    version = subprocess.check_output([server, "--version"], text=True, stderr=subprocess.STDOUT, env=env).strip()
    if version != reference["server_version"]:
        parser.error("use the same llama-server build as the reference run")
    dump(out / "metadata.json", dict(reference,
         model_repo="Qwen/Qwen2.5-Coder-3B-Instruct-GGUF", model_sha256=MODEL_SHA256,
         model_file="qwen2.5-coder-3b-instruct-q4_k_m.gguf", model_revision=MODEL_REVISION,
         started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(), output_formats=["schema"],
         baseline_metadata_sha256=sha256(baseline / "metadata.json"),
         followup_runner_sha256=sha256(__file__), collector_sha256=sha256(Path(__file__).with_name("run.py"))))
    with (out / "server.log").open("w", encoding="utf-8") as logs:
        process = subprocess.Popen([server, "-m", str(args.model.resolve()), "--host", str(endpoint),
                                    *reference["server_flags"]], stdout=logs, stderr=subprocess.STDOUT, env=env)
        try:
            wait_ready(endpoint, process)
            trials(env, out, endpoint, source, source / "ainpl", "schema")
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    with (out / "transcripts.jsonl.gz").open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as archive:
            for path in sorted((*out.glob("*.model.jsonl"), *out.glob("*.wire.jsonl"))):
                events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
                archive.write((json.dumps({"trace": path.name, "events": events}, ensure_ascii=False) + "\n").encode())


if __name__ == "__main__":
    main()
