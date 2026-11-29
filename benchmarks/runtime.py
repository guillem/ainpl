#!/usr/bin/env python3
"""Time the discount program as a standalone Wasm export and equivalent JS in a single Node host."""

import argparse
import hashlib
import json
import platform
import random
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples/discount.json"
BOUNDARIES = (-2147483648, -2147483647, -101, -1, 0, 1, 99, 100, 101, 2147483646, 2147483647)

NODE = r"""
'use strict';
const fs = require('node:fs');
const os = require('node:os');
const [wasmPath, inputPath, oraclePath, passesArg, pairsArg, warmupsArg, expectedArg] = process.argv.slice(2);
const inputs = Int32Array.from(JSON.parse(fs.readFileSync(inputPath, 'utf8')));
const expected = fs.readFileSync(oraclePath);
const bytes = fs.readFileSync(wasmPath);
const passes = Number(passesArg), pairs = Number(pairsArg), warmups = Number(warmupsArg);
const clock = process.hrtime.bigint;
const now = clock();
const moduleWasm = new WebAssembly.Module(bytes);
const ready = clock();
const instance = new WebAssembly.Instance(moduleWasm);
const instantiated = clock();
const wasmPayable = instance.exports.f_pay;
const firstValue = wasmPayable(inputs[0]);
const firstReturn = clock();
if (firstValue !== expected[0] || WebAssembly.Module.imports(moduleWasm).length !== 0) {
    throw new Error('unexpected first result or external Wasm import');
}

function jsCap(requested) {
    const result = requested < 0 ? 0 : (requested > 100 ? 100 : requested);
    if (!(result >= 0 && result <= 100)) throw new Error('discount postcondition failed');
    return result;
}

function jsPayable(requested) {
    return (100 - jsCap(requested | 0)) | 0;
}

// Data generation, reads, compilation, instantiation and the oracle run outside timed pairs.
for (let i = 0; i < inputs.length; i++) {
    if (wasmPayable(inputs[i]) !== expected[i] || jsPayable(inputs[i]) !== expected[i]) {
        throw new Error('oracle mismatch at input index ' + i);
    }
}

function batch(fn) {
    let checksum = 2166136261;
    for (let pass = 0; pass < passes; pass++) {
        for (let i = 0; i < inputs.length; i++) {
            checksum = Math.imul(checksum ^ fn(inputs[i]), 16777619) >>> 0;
        }
    }
    return checksum;
}

function measure(fn) {
    const start = clock();
    const checksum = batch(fn);
    const elapsed = Number(clock() - start);
    if (checksum !== Number(expectedArg)) throw new Error('timed checksum mismatch');
    return { elapsed_ns: elapsed, checksum };
}

for (let i = 0; i < warmups; i++) {
    if (i % 2 === 0) { measure(wasmPayable); measure(jsPayable); }
    else { measure(jsPayable); measure(wasmPayable); }
}
const samples = [];
for (let i = 0; i < pairs; i++) {
    const order = i % 2 === 0 ? ['wasm', 'js'] : ['js', 'wasm'];
    const sample = { order };
    for (const key of order) sample[key] = measure(key === 'wasm' ? wasmPayable : jsPayable);
    samples.push(sample);
}
console.log(JSON.stringify({
    node:process.version, v8:process.versions.v8, platform:process.platform, arch:process.arch,
    cpu:os.cpus()[0].model, samples,
    cold_module_ns:Number(ready - now), cold_instance_ns:Number(instantiated - ready),
    cold_first_call_ns:Number(firstReturn - instantiated), oracle_values:expected.length
}));
"""


def inputs_for(size, seed):
    rng = random.Random(seed)
    values = list(BOUNDARIES)
    while len(values) < size:
        group = (len(values) - len(BOUNDARIES)) % 4
        if group == 0:
            values.append(rng.randint(0, 100))
        elif group == 1:
            values.append(rng.randint(-2147483648, 2147483647))
        elif group == 2:
            values.append(rng.randint(-16, 116))
        else:
            values.append(rng.choice(BOUNDARIES))
    rng.shuffle(values)
    return values


def checksum_for(expected, passes):
    checksum = 2166136261
    for _ in range(passes):
        for value in expected:
            checksum = ((checksum ^ value) * 16777619) & 0xffffffff
    return checksum


def trial(args):
    inputs = inputs_for(args.size, args.seed)
    expected = bytes(100 - max(0, min(100, x)) for x in inputs)
    checksum = checksum_for(expected, args.passes)
    with tempfile.TemporaryDirectory(prefix="ainpl-runtime-", dir=args.temp_dir) as temp:
        root = Path(temp)
        cli = [str(args.binary), "--store", str(root / "program")]
        subprocess.run([*cli, "init"], check=True, capture_output=True)
        subprocess.run([*cli, "import", str(FIXTURE)], check=True, capture_output=True)
        artifact = root / "discount.wasm"
        start = time.perf_counter_ns()
        subprocess.run([*cli, "build", str(artifact)], check=True, capture_output=True)
        build_ns = time.perf_counter_ns() - start
        wasm = artifact.read_bytes()
        data = root / "inputs.json"
        oracle = root / "oracle.bin"
        host = root / "host.cjs"
        data.write_text(json.dumps(inputs, separators=(",", ":")), encoding="utf-8")
        oracle.write_bytes(expected)
        host.write_text(NODE, encoding="utf-8")
        run = subprocess.run([args.node, str(host), str(artifact), str(data), str(oracle), str(args.passes),
                              str(args.pairs), str(args.warmups), str(checksum)], check=True, stdout=subprocess.PIPE,
                             text=True)
        row = json.loads(run.stdout)
    calls = args.size * args.passes
    per_call = {arm: [s[arm]["elapsed_ns"] / calls for s in row["samples"]] for arm in ("wasm", "js")}
    ratios = [s["wasm"]["elapsed_ns"] / s["js"]["elapsed_ns"] for s in row["samples"]]
    row.update(seed=args.seed, input_count=args.size, passes=args.passes, pairs=args.pairs, warmup_pairs=args.warmups,
               expected_checksum=checksum, calls_per_measurement=calls, cold_cli_build_ns=build_ns,
               wasm_bytes=len(wasm), wasm_sha256=hashlib.sha256(wasm).hexdigest(),
               fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(), python=platform.python_version(),
               ns_per_call={arm: {"min": min(v), "median": statistics.median(v), "max": max(v)}
                            for arm, v in per_call.items()}, median_paired_wasm_over_js=statistics.median(ratios))
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "target/debug/ainpl")
    parser.add_argument("--node", default="node")
    parser.add_argument("--seed", type=int, default=19)
    parser.add_argument("--size", type=int, default=32768)
    parser.add_argument("--passes", type=int, default=32)
    parser.add_argument("--pairs", type=int, default=12)
    parser.add_argument("--warmups", type=int, default=6)
    parser.add_argument("--temp-dir", type=Path)
    args = parser.parse_args()
    if args.size < len(BOUNDARIES) or args.passes < 1 or args.pairs < 2 or args.pairs % 2 or args.warmups < 1:
        parser.error(f"size needs at least {len(BOUNDARIES)} entries, positive passes/warmups and a positive even pair count")
    args.binary = args.binary.resolve()
    print(json.dumps(trial(args), separators=(",", ":")))


if __name__ == "__main__":
    main()
