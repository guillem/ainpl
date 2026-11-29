# Local model pilot on discount-policy discovery

On November 29, 2026, Qwen2.5-Coder-0.5B-Instruct passed **0 of 32** controlled trials, and a matched 3B checkpoint passed **0 of 16**. The 0.5B model guessed file paths or function IDs, or submitted a finish action after a malformed action. The 3B model searched 123 times and retrieved no matches. Neither checkpoint reached a correct edit. The pilot provides no successful-task denominator for comparing languages, token cost per success or completion time per success.

## Task and controls

The developer had to trace the shared policy behind wholesale quotes, change its cap from 80 to 90, preserve checkout and refund behavior, and report the complete set of direct callers. Each fixture had 12 unrelated functions and two wholesale callers. The grader checked behavior on 68 caller/input combinations, the identity of the changed entity, interfaces, contracts, collateral changes and reported callers. Python candidates were interpreted by the fixture's closed AST evaluator. AINPL candidates went through the local semantic store and interpreter. The agent received the same business request, the arm's language primer and its available tools. [Discovery specification](discovery.md)

The machine was an Apple M6 Mac mini with 16 GB of unified memory. The inference server used six CPU threads, one slot, no GPU layers, disabled prompt caching and a 4,096-token context. It served the official Q4_K_M checkpoint via a local Unix socket. The runtime was llama.cpp build 12774 at commit `171527522`. The inference and grading processes ran locally. [Pinned Qwen GGUF](https://huggingface.co/Qwen/Qwen2.5-Coder-0.5B-Instruct-GGUF/tree/ebb2015119c907b064c512bf053e945850b5875f) · [Run metadata and SHA-256 digests](../benchmarks/pilot/recorded/metadata.json)

An exploratory 16-trial run produced zero successful edits. A source digest changed during that run, so the tables below include only the controlled trials. Before starting those trials, the runner copied the harness sources and AINPL executable, recorded their content digests and used that snapshot in both decoding conditions.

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

## Matched 3B follow-up

The second experiment replaced only the checkpoint with Qwen2.5-Coder-3B-Instruct Q4_K_M in the action-schema condition. It used the first run's copied executable, driver, discovery harness, four seeds, 4 × 4 arm schedule, prompt, grammar, sampling settings, thread count and budgets. The 2.1 GB weights remained on the external volume. The publisher lists this checkpoint under the Qwen research license. [Pinned 3B model and license](https://huggingface.co/Qwen/Qwen2.5-Coder-3B-Instruct-GGUF/tree/f74adce6aa16316c625447af059dbebe4983757c) · [3B run metadata](../benchmarks/pilot/recorded-3b/metadata.json)

| Arm | 0.5B successes | 3B successes | 3B calls / errors | 3B searches | 3B deadline expirations | Reported 3B input tokens | Reported 3B output tokens | Median 3B wall s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Python text | 0/4 | 0/4 | 37 / 0 | 37 | 4/4 | 16,248 | 793 | 60.05 |
| Python semantic | 0/4 | 0/4 | 34 / 0 | 34 | 4/4 | 15,594 | 881 | 60.06 |
| AINPL text | 0/4 | 0/4 | 34 / 15 | 19 | 3/4 | 16,003 | 873 | 60.14 |
| AINPL semantic | 0/4 | 0/4 | 33 / 0 | 33 | 4/4 | 15,370 | 859 | 60.13 |

The 3B model issued **123 searches**, each of which returned an empty list. It spent 15 other calls on unavailable file paths. In one Python text trial, it repeatedly searched the source for `discount-discovery-v1`, the protocol label from the task envelope. In an AINPL text trial it searched for the phrase `shared policy for wholesale quotes` and then attempted to read an invented Python path. The search APIs match literal substrings. All 16 trials retained the original programs, failed the wholesale behavior requirement and reported the wrong affected callers. [3B scored rows](../benchmarks/pilot/recorded-3b/results.jsonl) · [3B model and tool transcripts](../benchmarks/pilot/recorded-3b/transcripts.jsonl.gz)

The time limit interrupted an inference request in 15 trials. The collector counted those trials as failures and the grader assessed their last completed tool action. The 139 completed generations account for 63,215 input and 3,406 output tokens. The server supplied no final usage packet for each interrupted request, so these are lower bounds on total token use. An initial 3B collection attempt stopped after the first deadline because the collector treated an HTTP timeout as an infrastructure error. After fixing that classification, the full schedule ran from the start. The table includes every trial in that complete schedule.

Both checkpoints use the same quantization designation, with different learned parameters, model capacities and inference speeds. A common wall-clock budget gives each a different number of generation opportunities. This comparison cannot isolate a parameter-count effect. A next experiment could describe substring matching explicitly in every tool menu and measure how often the first search retrieves a real handle, before comparing completed edits.

## Reproduce and inspect

The following command verifies the committed transcript hashes, scheduled arm order and seed pairing, the model and grader exchanges, and per-turn preflight and reported token counts and regenerates the measured table without a model. Running it with `--regrade /path/to/ainpl` also replays the captured actions against fresh fixtures and compares every tool reply and correctness check. Set `TMPDIR` to the intended scratch directory for regrading.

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

Run the 3B action-schema condition against the completed baseline directory. The follow-up checks the frozen file digests and server build before starting inference. To inspect the published 3B evidence directly, use `python3 -B benchmarks/pilot/summarize.py benchmarks/pilot/recorded-3b`.

```sh
hf download Qwen/Qwen2.5-Coder-3B-Instruct-GGUF qwen2.5-coder-3b-instruct-q4_k_m.gguf \
  --revision f74adce6aa16316c625447af059dbebe4983757c --local-dir "$PILOT_DIR/model-3b"
python3 -B benchmarks/pilot/followup.py --baseline-dir "$PILOT_DIR/run-01" \
  --model "$PILOT_DIR/model-3b/qwen2.5-coder-3b-instruct-q4_k_m.gguf" \
  --output-dir "$PILOT_DIR/run-3b"
python3 -B benchmarks/pilot/summarize.py "$PILOT_DIR/run-3b" --regrade "$PILOT_DIR/run-01/snapshot/ainpl"
```
