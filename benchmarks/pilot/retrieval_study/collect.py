"""Run the preregistered four-trial local retrieval pilot."""
import argparse
import datetime
import gzip
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
from study import BASE, DESIGN, HERE, MODEL, SCHEDULE, evidence, hashfile, unpack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--binary-sha256", required=True)
    parser.add_argument("--binary-revision", required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--server", default="llama-server")
    parser.add_argument("--after-pilot", type=Path, help="wait for the completed 16-trial pilot archive before starting")
    parser.add_argument("--resume", action="store_true", help="resume after a prefix of fully archived trial rows")
    args = parser.parse_args()
    if args.after_pilot:
        completed = args.after_pilot / "transcripts.jsonl.gz"
        deadline = time.monotonic() + 600
        while not completed.is_file():
            if time.monotonic() >= deadline:
                raise TimeoutError("Earlier pilot has not completed")
            time.sleep(1)
        if len((args.after_pilot / "results.jsonl").read_text().splitlines()) != 16:
            raise ValueError("Earlier pilot lacks 16 scored trials")
    if hashfile(args.model) != MODEL or hashfile(args.binary) != args.binary_sha256 or hashfile(HERE / "design.md") != DESIGN:
        parser.error("Pinned model, executable or design does not match")
    out = args.output_dir.resolve()
    out.mkdir(exist_ok=args.resume, parents=True)
    snapshot, scratch, endpoint = out / "snapshot", out / "scratch", out / ("llama-resumed.sock" if args.resume else "llama.sock")
    binary = snapshot / "ainpl"
    study_dir = snapshot / "benchmarks/pilot/retrieval_study"
    if not args.resume:
        scratch.mkdir()
        unpack(snapshot)
        shutil.copy2(args.binary, binary)
        study_dir.mkdir()
        for n in ("study.py","collect.py","design.md","inputs.json.gz"):
            shutil.copy2(HERE/n, study_dir/n)
        recorded = study_dir.parent / "recorded"
        recorded.mkdir()
        shutil.copy2(HERE.parent / "recorded/metadata.json", recorded / "metadata.json")
    frozen = snapshot / "benchmarks/pilot"
    sys.path.insert(0, str(frozen))
    from run import wait_ready, dump
    server = shutil.which(args.server)
    env = dict(os.environ, TMPDIR=str(scratch), HF_HOME=str(out/"cache/hf"), XDG_CACHE_HOME=str(out/"cache"),
               PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1")
    version = subprocess.check_output([server,"--version"], stderr=subprocess.STDOUT, text=True, env=env).strip()
    if version != BASE["server_version"]:
        parser.error("llama-server differs from frozen pilot")
    metadata = {"schedule": SCHEDULE, "settings": BASE["settings"], "flags": BASE["server_flags"],
                "model_revision": "f74adce6aa16316c625447af059dbebe4983757c", "model_sha256": MODEL,
                "binary_sha256": hashfile(binary), "binary_revision": args.binary_revision,
                "search_source_sha256":hashfile(HERE.parents[2] / "src/search.rs"),
                "inputs_sha256": BASE["inputs_sha256"], "server_version": version, "server_sha256":hashfile(server),
                "platform":platform.platform(), "python":platform.python_version(),
                "study_sha256":{n:hashfile(HERE/n) for n in ("study.py","collect.py","design.md","inputs.json.gz")},
                "started_utc":datetime.datetime.now(datetime.timezone.utc).isoformat()}
    traces = {}
    completed = []
    if args.resume:
        original = json.loads((out/"metadata.json").read_text())
        for field in ("settings","model_sha256","binary_sha256","binary_revision","server_sha256","search_source_sha256","flags"):
            if original[field] != metadata[field]:
                parser.error(f"Cannot resume with changed {field}")
        for name, h in original["study_sha256"].items():
            if hashfile(study_dir/name) != h:
                parser.error(f"Frozen snapshot differs: {name}")
        original["resumed_utc"] = metadata["started_utc"]
        original["resumed_observer_sha256"] = metadata["study_sha256"]
        metadata = original
        for line in (out/"results.jsonl").read_text().splitlines():
            row = json.loads(line)
            seed, condition = row["seed"], row["condition"]
            completed.append((seed,condition))
            for kind in ("model","wire"):
                file = out/f"{seed}-{condition}.{kind}.jsonl"
                if hashfile(file) != row[f"{kind}_trace_sha256"]:
                    parser.error("Stored row and trace digest disagree")
                traces[file.name] = file.read_text()
        if completed != SCHEDULE[:len(completed)]:
            parser.error("Cannot resume a non-prefix schedule")
        archived = {name: (study_dir/name).read_text() for name in ("study.py","collect.py")}
        (out/"initial-observer.json.gz").write_bytes(gzip.compress(json.dumps(archived).encode(),mtime=0))
    dump(out/"metadata.json", metadata)
    with (out/("server-resumed.log" if args.resume else "server.log")).open("w") as log:
        proc = subprocess.Popen([server,"-m",args.model.resolve(),"--host",endpoint,*BASE["server_flags"]], env=env,
                                stdout=log, stderr=subprocess.STDOUT)
        try:
            wait_ready(endpoint, proc)
            for seed, condition in SCHEDULE[len(completed):]:
                trial = f"{seed}-{condition}"
                model, wire = [out/f"{trial}.{kind}.jsonl" for kind in ("model","wire")]
                if model.exists() or wire.exists():
                    raise ValueError(f"Preserve preexisting partial trial: {trial}")
                trial_env = dict(env, AINPL_PILOT_SOCKET=str(endpoint), AINPL_PILOT_SEED=str(seed),
                                 AINPL_PILOT_EVENTS=str(model), AINPL_PILOT_FORMAT="schema")
                cmd = [sys.executable,"-B",str(study_dir/"study.py"),str(snapshot),condition,"--binary",str(binary),
                       "--driver",str(frozen/"driver.py"),"--arms","ainpl-semantic","--seeds",str(seed),
                       "--sizes","12","--fanouts","2","--max-calls","12","--driver-timeout","70",
                       "--temp-dir",str(scratch),"--trace",str(wire)]
                done = subprocess.run(cmd, env=trial_env, capture_output=True, text=True, timeout=120)
                if done.returncode not in (0,1) or not done.stdout.strip():
                    raise RuntimeError(f"Infrastructure failure for {trial}: {done.stderr}")
                (out/f"{trial}.grader.json").write_text(done.stdout)
                row = json.loads(done.stdout)
                for file in [model, wire]:
                    traces[file.name] = file.read_text()
                records = [[json.loads(s) for s in traces[f.name].splitlines()] for f in [model, wire]]
                row.update(evidence(row, *records), condition=condition, model_trace_sha256=hashfile(model), wire_trace_sha256=hashfile(wire))
                with (out/"results.jsonl").open("a") as f:
                    print(json.dumps(row,separators=(",",":")), file=f)
                print(f"{trial}: success={row['success']} entry={bool(row['entry_lookup'])} {row['termination']}",flush=True)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    (out/"transcripts.json.gz").write_bytes(gzip.compress(json.dumps(traces,sort_keys=True).encode(),mtime=0))


if __name__ == "__main__":
    main()
