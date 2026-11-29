# Runtime of a compiled discount calculation

The benchmark imports `examples/discount.json`, builds a standalone WebAssembly module, and calls its exported `f_pay` from Node. The function returns the payable percentage after clamping a signed i32 discount to 0–100. The JavaScript comparison implements the same two functions and the same runtime postcondition on the clamped discount. Both implementations use the same input array, checksum loop and Node process. [Discount fixture](../examples/discount.json)

## Reproduction

The harness requires a built AINPL CLI, standard Python and Node with WebAssembly support. It emits a single JSON record containing all paired elapsed times, their order and checksums, runtime versions, hardware, module digest, module size and summary statistics. Scratch projects, host source and generated inputs live in a temporary directory. Use `--temp-dir` to select its parent.

```sh
cargo build --locked --offline
python3 -B benchmarks/runtime.py
```

For an offline correctness smoke test in CI, reduce the workload. Success depends on correctness and the absence of Wasm imports. There is no timing threshold.

```sh
python3 -B benchmarks/runtime.py --size 512 --passes 2 --pairs 2 --warmups 2
```

Use `--seed`, `--size`, `--passes`, `--pairs`, `--warmups`, `--binary` and `--node` for controlled variations. An even measured pair count balances which implementation runs first.

## What is timed

- Python prepares a fixed, shuffled array before launching Node. It always includes signed i32 endpoints, their immediate interior neighbors, negative discounts, zero and both sides of the 100-percent clamp. Additional values mix uniform valid percentages, uniform signed i32s, a narrow range around the clamp and boundary samples. The fixture accepts every input in this distribution.
- An independent Python oracle calculates every expected output and the unsigned 32-bit rolling checksum of every repeated output. Before warmup, Node checks each individual Wasm and JavaScript result against the corresponding oracle byte. Every warmup and measured batch returns a checksum that must also match the oracle.
- The default workload has 32,768 inputs, 32 passes per batch, six warmup pairs and 12 measured pairs. Each measured sample performs 1,048,576 calls. The first arm alternates each pair. Node uses its monotonic high-resolution timer around the shared invocation and checksum loop. Input preparation, I/O, artifact construction, instantiation, validation, warmup and reporting occur outside that timed interval. [Node high-resolution timer](https://nodejs.org/api/process.html#processhrtimebigint)
- Cold observations use a new CLI process for building and a new Node process for module initialization. The CLI measurement includes process startup, reading and validating the committed graph and writing the artifact. Node separately measures constructing `WebAssembly.Module` from bytes already in memory, creating `WebAssembly.Instance` and looking up and invoking the export once. Cold here describes process-local state. Filesystem caches may be warm, and V8 can compile or optimize Wasm functions after module construction. [V8 Wasm compilation pipeline](https://v8.dev/docs/wasm-compilation-pipeline)

## Observed results

Three sequential invocations used the default seed 19, the debug AINPL CLI, Node 26.13.1 and V8 14.6.202.34-node.40 on macOS ARM64 (Apple M6). All **32,768 individual output checks per implementation** passed in each invocation. Every measured batch produced checksum **2,272,531,525**. Each build produced the same **122-byte** import-free Wasm artifact, SHA-256 `4565a1bf4712f09784581a49626fded42857f3ff2e1ff616492228e48d1e6193`.

| Fresh process | Wasm median ns/call | JS median ns/call | Median paired Wasm/JS time | CLI build ms | Module construction µs | Instantiation µs | First call µs |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 6.89 | 5.99 | 1.20 | 6.03 | 73.6 | 11.4 | 36.2 |
| 2 | 6.85 | 5.78 | 1.14 | 4.90 | 102.4 | 19.3 | 54.1 |
| 3 | 7.34 | 5.46 | 1.33 | 4.56 | 79.6 | 15.4 | 43.2 |

The tiny exported function ran more slowly than the JavaScript comparison in these paired medians. The measured path includes a JavaScript-to-Wasm call for every input, a shared JavaScript loop and checksum arithmetic. JIT specialization, tiering, clock resolution and concurrent machine activity can materially affect these short timings. Larger computations per export, other engines, sum-type values and realistic application workloads require separate experiments.
