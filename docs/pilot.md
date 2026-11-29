# Local model pilot on discount-policy discovery

On November 29, 2026, Qwen2.5-Coder-0.5B-Instruct completed **0 of 32** controlled trials. It made no successful repository reads or writes. Across four seeded copies of the project, the model guessed file paths or function IDs, or submitted a finish action after a malformed action. It never searched for the wholesale entry point. This checkpoint provided no successful-task denominator for comparing languages, token cost per success or completion time per success.

## Task and controls

The developer had to trace the shared policy behind wholesale quotes, change its cap from 80 to 90, preserve checkout and refund behavior, and report the complete set of direct callers. Each fixture had 12 unrelated functions and two wholesale callers. The grader checked behavior on 68 caller/input combinations, the identity of the changed entity, interfaces, contracts, collateral changes and reported callers. Python candidates were interpreted by the fixture's closed AST evaluator. AINPL candidates went through the local semantic store and interpreter. The agent received the same business request, the arm's language primer and its available tools. [Discovery specification](discovery.md)

The machine was an Apple M6 Mac mini with 16 GB of unified memory. The inference server used six CPU threads, one slot, no GPU layers, disabled prompt caching and a 4,096-token context. It served the official Q4_K_M checkpoint via a local Unix socket. The runtime was llama.cpp build 12774 at commit `171527522`. The inference and grading processes ran locally. [Pinned Qwen GGUF](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF/tree/ebb2015119c907b064c512bf053e945850b5875f) · [Run metadata and SHA-256 digests](../benchmarks/pilot/recorded/metadata.json)

An exploratory 16-trial run produced zero successful edits. A source digest changed while those trials were running, so those observations are excluded from every table and denominator below. The controlled rerun copied the harness sources and AINPL executable to an immutable-for-the-run directory before starting any trials. It compared two decoding conditions on that same snapshot:

- **JSON object.** The grammar constrained output to JSON. The model had to use the advertised operation and supply its named fields at the top level.
- **Action schema.** The grammar used the advertised menu to constrain the operation name, required fields and field types. The model still chose each operation and supplied the file/ID and edit. The tool grammar supplied zero repository handles.

Each condition used the same four fixture and sampling seeds, 19, 37, 61 and 89. Each block ran all four arms in a cyclically rotated order, so every arm occupied each ordinal position once per condition. Every trial started with fresh agent history and a fresh program. Generation temperature was 0.2 with top-p 0.95 and top-k 40. The turn seed was the block seed plus the zero-based turn number. Each trial allowed 12 tool calls, 16 model turns, 60 seconds, 24,000 cumulative input tokens and 2,048 cumulative generated tokens. Individual replies could use up to 192 generated tokens. The runner used the same system instruction and budgets for every arm. [Driver](../benchmarks/pilot/driver.py) · [Runner](../benchmarks/pilot/run.py)

## Controlled results

Calls count attempted tool operations before finish. Input tokens include system text, the task, tool descriptions and replayed conversation history. Generated tokens include malformed replies and finish actions. Token columns sum all four trials in their row using llama.cpp's actual usage reports. The driver also tokenized each serialized chat template before generation and compared its count with the reported input usage. The grammar itself is server configuration. Median wall time includes tool interaction and grading, measured after fixture setup and model startup.

| Output condition | Arm | Successes | Calls / errors | Input tokens | Generated tokens | Median wall s |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| JSON object | Python text | 0/4 | 4 / 4 | 2,532 | 328 | 1.17 |
| JSON object | Python semantic | 0/4 | 4 / 4 | 2,697 | 341 | 1.23 |
| JSON object | AINPL text | 0/4 | 4 / 4 | 2,772 | 533 | 1.53 |
| JSON object | AINPL semantic | 0/4 | 0 / 0 | 3,143 | 651 | 1.92 |
| Action schema | Python text | 0/4 | 4 / 4 | 2,570 | 338 | 1.35 |
| Action schema | Python semantic | 0/4 | 4 / 4 | 2,701 | 317 | 1.29 |
| Action schema | AINPL text | 0/4 | 4 / 4 | 2,620 | 297 | 1.46 |
| Action schema | AINPL semantic | 0/4 | 2 / 2 | 3,104 | 576 | 2.04 |

All 32 trials ended with a model-issued finish action. The 64 generations consumed 22,139 input and 3,381 output tokens. In the JSON-object condition, all 12 dispatched operations nested their arguments under `args`, so the tool could not find the required top-level file or ID. In the schema condition, all 14 dispatched operations had the required fields and requested a nonexistent entity. For example, the first Python text trial asked to edit `discount-discovery-v1.py`, taking the protocol name for a project filename. The tool reported an unknown source file, and the model submitted that filename as its affected caller. Two completions in each condition hit the per-reply token limit and received a format-repair turn. Every final grade recorded the original interfaces and unchanged checkout/refund behavior, together with a missing wholesale change and incorrect caller report. [All scored rows](../benchmarks/pilot/recorded/results.jsonl) · [Complete model and tool transcripts, gzip JSON Lines](../benchmarks/pilot/recorded/transcripts.jsonl.gz)

The result identifies a discovery failure before substantive editing. Four fixed seeds on one task and one small quantized checkpoint give little information about other agents. The tool schemas, language familiarity, short system prompt and per-reply limit all influence the result. The cyclic schedule balances position within a condition. The two decoding conditions ran sequentially, so timing comparisons between them also include possible order effects.

## Reproduce and inspect

Verify the committed transcript hashes, trial coverage and per-turn token sums and regenerate the measured table without a model:

```sh
python3 -B benchmarks/pilot/summarize.py
```

For a new run, build AINPL and install a compatible `llama-server` and `hf` CLI. Choose a scratch directory on your external volume for the model and inference outputs. The first command that contacts the Hub fetches one public checkpoint, approximately 491 MB. Afterward, the runner verifies its SHA-256 digest and uses offline mode. CPU timing and sampled outputs can vary with runtime and hardware.

```sh
cargo build --locked
export PILOT_DIR=/path/on/external/volume/ainpl-pilot
export HF_HOME="$PILOT_DIR/hf"
export TMPDIR="$PILOT_DIR/scratch"
mkdir -p "$TMPDIR"
hf download Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF qwen2.5-coder-0.5b-instruct-q4_k_m.gguf \
  --revision ebb2015119c907b064c512bf053e945850b5875f --local-dir "$PILOT_DIR/model"
python3 -B benchmarks/pilot/run.py \
  --model "$PILOT_DIR/model/qwen2.5-coder-0.5b-instruct-q4_k_m.gguf" \
  --output-dir "$PILOT_DIR/run-01"
python3 -B benchmarks/pilot/summarize.py "$PILOT_DIR/run-01"
```

Use a fresh output-directory name for each run. It contains the copied harness and executable, individual transcripts, the server log, trial rows, metadata, and the combined transcript archive. The committed evidence includes every scored trial, generation, tool response and termination reason.
