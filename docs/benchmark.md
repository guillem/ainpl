# Evaluating scoped program edits

The experiment asks whether a stable program graph reduces the context an agent needs to change a small component as its surroundings grow. A two-by-two design varies the language and the editing interface independently. The initial experiment exercises the harness with a scripted reference driver. An independent, language-neutral oracle scores each result.

| Arm | Artifact visible to the driver | Edit interface |
| --- | --- | --- |
| `python-text` | One importable, annotated Python file per function | List, read or replace a named file |
| `python-semantic` | The same Python files | AST-based inspection, body or signature replacement, function creation, caller-aware rename |
| `ainpl-text` | One editable, pretty-printed JSON function record per stable ID from a real program export | The same file tools, followed by a transactional import |
| `ainpl-semantic` | The same program through the Rust JSONL API | Scoped symbol queries and mutations, plus program export/import |

All arms expose execution on a driver-selected input. The harness handles project setup, temporary transactions and final validation. Both file arms allow a targeted one-function read. The Python adapter implements the corpus's small subset of annotated functions, expressions and assertions with the standard library AST. AINPL file mode measures a per-entity interchange format. A compact editable projection, a full Python language server and conventional patch tools are additional comparison conditions. [Python AST documentation](https://docs.python.org/3/library/ast.html)

## Reproduction

Use Python 3.9+ with its standard library and a built AINPL executable. From the repository root, collect one JSONL result per arm, task and size.

```sh
cargo build --locked
python3 -B benchmarks/run.py --sizes 0 32 --trace /tmp/ainpl-trace.jsonl > /tmp/ainpl-results.jsonl
python3 -B benchmarks/run.py --sizes 0 --baseline unchanged > /tmp/ainpl-controls.jsonl
```

Run a single paired task or use another build with the following options.

```sh
python3 -B benchmarks/run.py --tasks interface --sizes 0 64
python3 -B benchmarks/run.py --arms python-text python-semantic --tasks repair --sizes 0
python3 -B benchmarks/run.py --binary target/release/ainpl --tasks rename --sizes 0
```

Fixtures use fixed IDs, deterministic source generation and explicit test inputs. Each condition starts in a fresh temporary project. No keys, external services or model are required. The reference run exits successfully when every trial passes. The unchanged negative control exits successfully when every trial fails. Preserve JSONL, the Git revision, build profile and runtime versions with any published result. Timing changes across runs.

## Tasks and oracle

| Task | Requirement beyond a successful build |
| --- | --- |
| `initial` | Create a typed nonnegative floor function with an explicit postcondition |
| `repair` | Fix negative inputs that incorrectly return 1 while retaining the weaker nonnegative contract |
| `extend` | Add a Boolean billability function that delegates to the existing helper |
| `refactor` | Replace an inline computation with a call, preserving caller output |
| `rename` | Change the public name and preserve the caller and signature |
| `interface` | Add a Boolean input and adapt the dependent function |
| `understand` | Identify the immediate callee and a concrete output without changing the project |
| `local` | Change one billing case, retaining every unrelated entity |
| `contract` | Change behavior at zero while retaining the explicit nonnegative postcondition |

The same oracle checks signatures, public names, declared contracts, required call edges, collateral changes and typed outputs in every arm. Concrete inputs include the signed i32 endpoints, negatives, zero and both sides of the special case. Boolean results are type-checked separately because Python considers `True == 1`. Increasing `--sizes` adds independent functions. The evaluator runs Python in a fresh Python interpreter and AINPL through its Rust interpreter. WebAssembly equivalence is covered by the compiler tests. These finite cases provide empirical evidence. The corpus and oracle are public for reproducibility.

The scripted driver knows the reference solution, target IDs and intended retrieval sequence. Its job is to verify that every interface can express each task, expose wire payload differences, and detect incomplete tooling. Its actions are available in the trace. A target can be retrieved directly even in a large fixture. Discovery from an ambiguous requirement, cross-module fan-out and changes with several plausible solutions need separate experiments.

## Observed scripted results with the original tool menu

On macOS ARM64 with Python 3.15.2 and a debug AINPL build, all **72/72** reference trials passed at sizes 0 and 32, including 1,520 scalar comparisons. All **36/36** unchanged candidates failed at size 0. Selected counts below sum `action_bytes + response_bytes`. The task envelope is excluded from this column. The full trace records it, including the fixture size.

| Task and unrelated functions | Python text | Python semantic | AINPL JSON text | AINPL semantic |
| --- | ---: | ---: | ---: | ---: |
| Repair, 0 | 373 | 381 | 857 | 403 |
| Repair, 32 | 373 | 381 | 857 | 403 |
| Rename, 0 | 719 | 597 | 1,219 | 610 |
| Interface change, 0 | 749 | 786 | 1,694 | 1,590 |
| Interface change, 32 | 749 | 786 | 1,694 | 14,670 |

Scoping kept the repair exchange constant for all four arms. The Python file arm used the fewest bytes for this repair. Both semantic rename operations avoided rewriting a caller file through the agent interface. The native signature-change payload grew more than ninefold because the API required a whole-program round trip. That result motivated a second experiment with a scoped signature operation. These measurements cover preselected interactions and fixed test inputs. Model reliability, token consumption and cost require actual model trials.

### Tokenizing the repair exchange

We also encoded each compact JSONL message independently with `cl100k_base` in tiktoken 0.12.0. Each message includes its terminating newline. `encode_ordinary` treats special-token spellings as ordinary text and adds no beginning-of-sequence or chat-template tokens. The official vocabulary has SHA-256 `223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7`. [Versioned encoding definition](https://github.com/openai/tiktoken/blob/0.12.0/tiktoken_ext/openai_public.py) · [tiktoken 0.12.0](https://pypi.org/project/tiktoken/0.12.0/)

| Repair arm | Task and tool envelope | Driver actions | Tool responses | Total wire tokens |
| --- | ---: | ---: | ---: | ---: |
| Python text | 130 | 67 | 52 | 249 |
| Python semantic | 145 | 42 | 74 | 261 |
| AINPL JSON text | 131 | 161 | 146 | 438 |
| AINPL semantic | 174 | 43 | 77 | 294 |

All four repair counts were identical at 0 and 32 unrelated functions. The native AINPL edit reduced the action and response total from 307 to 120 tokens compared with its text arm, while its larger tool envelope cost another 43 tokens. The Python text arm had the lowest overall count. For the signature change, the native AINPL total grew from 628 to 4,788 as the whole-program exchange picked up the extra functions. These counts characterize one scripted interaction and one vocabulary. Actual model context replay, generation, billing and task success require model trials.

The optional encoder runs entirely from a populated local cache. The following commands reproduce the tokenizer experiment from the repository root. The original run used CPython 3.9.6 for the encoder on macOS ARM64. Use a compatible local Python path when selecting the virtual environment interpreter. The installation and vocabulary preparation access the public package and vocabulary servers once.

```sh
token_env_dir=$(mktemp -d)
uv venv "$token_env_dir/venv" --python /usr/bin/python3
uv pip install --python "$token_env_dir/venv/bin/python" 'tiktoken==0.12.0'
. "$token_env_dir/venv/bin/activate"
export TIKTOKEN_CACHE_DIR="$token_env_dir/vocab"
python -c 'import tiktoken; tiktoken.get_encoding("cl100k_base")'
python -B benchmarks/run.py --tasks repair interface --sizes 0 32 \
  --tokenizer ./benchmarks/cl100k_tokens.py > /tmp/ainpl-token-counts.jsonl
```

### Follow-up experiment with scoped signature changes

The first scaling result prompted a new `update_signature` operation. In the `scoped` condition, the native driver inspects the two functions, updates the callee signature, and replaces the callee and caller bodies in one draft transaction. In the default `snapshot` condition it inspects both functions and performs an export and import. Both paths commit through the same validation and pass the same 30 scalar checks per fixture.

| Unrelated functions | Snapshot action + response bytes | Scoped action + response bytes | Snapshot total wire tokens | Scoped total wire tokens |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 1,590 | 924 | 628 | 451 |
| 32 | 14,670 | 924 | 4,788 | 451 |
| 128 | 54,142 | 924 | 17,268 | 451 |

The scoped edit used five calls, one more than the snapshot edit. Its 451 tokens comprise a 184-token envelope, 114 action tokens and 153 response tokens. Adding the entry to the tool menu also costs seven envelope tokens in the repair task, where the driver never calls it. Repair totals with the enlarged menu were 301 for native AINPL, 438 for JSON text, 261 for Python semantic and 249 for Python text at sizes 0 and 32. The three control arms reproduced their original payloads and checks. The constant native wire size here measures agent-visible exchanges. The implementation still incurs internal work to load and validate a project.

With a prepared encoder environment, run both conditions on all arms and reproduce the larger native fixture separately.

```sh
for mode in snapshot scoped; do
  python -B benchmarks/run.py --native-signatures "$mode" --tasks repair interface \
    --sizes 0 32 --tokenizer ./benchmarks/cl100k_tokens.py > "/tmp/ainpl-$mode.jsonl"
  python -B benchmarks/run.py --native-signatures "$mode" --arms ainpl-semantic \
    --tasks interface --sizes 128 --tokenizer ./benchmarks/cl100k_tokens.py > "/tmp/ainpl-$mode-128.jsonl"
done
```

This shorter CI check exercises the scoped edit without installing a tokenizer.

```sh
python3 -B benchmarks/run.py --native-signatures scoped --arms ainpl-semantic --tasks interface --sizes 0 32
```

## Local agent protocol

Pass `--driver /absolute/path/to/executable` to start a fresh trusted local adapter in each trial. The adapter receives a JSONL envelope containing the task prompt, arm, field schema and available calls. It writes a JSON object with an `op` field and the corresponding named arguments, flushes stdout, and reads one JSONL response. Driver logs belong on stderr. The harness permits 64 tool calls and waits up to 120 seconds for each driver response by default. Override these with `--max-calls` and `--driver-timeout`. Adapters and generated Python run with the local account's permissions. Run untrusted participants in an independently isolated environment.

In text arms, `file` takes a fixture file name such as `floor.py` or `floor.json`. In semantic arms, `id` takes its base ID. Initial creation uses the `function` schema in the envelope. Native operations accept the documented API arguments with a harness-managed transaction ID. Here is a possible driver action and reply in the Python semantic arm.

```jsonl
{"op":"replace_implementation","id":"floor","body":"x if x >= 0 else 0"}
{"ok":true,"result":true}
```

Send `{"op":"finish"}` to grade the candidate. For the understanding task, pass the requested object in `answer`. An adapter that collects provider usage may include `usage` in its finish message with total `input_tokens`, `output_tokens` and optional `cost_usd`. These are adapter-reported totals, which should include the initial prompt, tool schemas, outputs, repeated history and repairs. The harness leaves unavailable fields null. Use an explicitly authorized provider wrapper for any future paid runs.

## Metrics and interpretation

- `action_bytes`, `response_bytes` and `prompt_bytes` count UTF-8 bytes in compact protocol JSON, including the terminating newline. `action_bytes` includes the finish message. Actual Rust work such as reading a snapshot or locking a store occurs behind the agent-visible interface. The trace captures the complete counted exchange.
- `tool_calls` counts operations before finish, and `tool_errors` counts failed tool replies. `interaction_ms`, `grading_ms` and `wall_ms` exclude fixture setup. The CLI subprocess and storage costs are part of native operation time. Use a separate runtime benchmark for generated program performance.
- `success` requires every applicable check. `passed_values` and `total_values` give case coverage. Candidates that fail to load or execute have an `error`. Report all failures in success rates, including timeouts.
- For tokenization with a specific local vocabulary, pass `--tokenizer /absolute/path/to/encoder`. This executable reads one JSON array of exact wire strings and returns an equally sized JSON array of integer counts. `once_encoded_wire_tokens` sums these independently encoded messages by direction. Record the encoder version, vocabulary and special-token handling. Provider-billed tokens also depend on prompts, conversation templates and context replay.
- The default native comparison (`--native-signatures snapshot`) retains the original version 1 tool menu and exercises the full export and import. The `scoped` condition adds `update_signature(id,params,returns)` to that menu. Native rows in this condition carry `"native_signatures":"scoped"`. The other three arms use the same prompts and operations in both runs.

For model trials, fix the commit, model version, tool permissions, prompt templates, documentation budget, time and call limits. Count any language tutorial against the context budget. Pair tasks and sizes across arms, randomize condition order, isolate histories, repeat with independent seeds and report confidence intervals alongside failure cases. Include multiple models with different language familiarity. Compare the two interfaces within each language before interpreting the difference between languages. SWE-agent motivates controlling the agent-facing tools, SWE-bench provides executable change-task evaluation, and AppWorld illustrates checking collateral changes in addition to the requested state. [SWE-agent](https://swe-agent.com/latest/background/aci/) · [SWE-bench](https://www.swebench.com/original.html) · [AppWorld](https://arxiv.org/abs/2407.18901)
