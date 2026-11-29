# Finding the right discount policy

The discovery experiment starts with a support request. Wholesale quotes should admit discounts up to 90 percent. Retail checkout must retain its 80 percent cap and refunds must keep their previous behavior. The driver must change one shared policy and report every function that directly calls it.

The program contains three identically behaving discount policies with different public names in a pricing module. The seed shuffles which policy governs each channel. Wholesale, checkout and refund functions call across module boundaries. Partner integrations introduce additional wholesale callers. Functions and modules receive reproducible opaque IDs from the seed. Every driver in an arm receives the same business prompt and tool menu across all seeds and sizes. The prompt contains no target ID, file path, policy name, seed, caller count, caller list or grading inputs.

Two independent parameters make different costs observable.

- `--sizes N` adds N unrelated reporting functions. Every fourth name includes “quote”, a realistic near match for a broad search.
- `--fanouts F` sets the number of actual callers of the wholesale policy, including the original quote entry point. Changing fan-out adds routes in the partner module. The existing target and IDs stay stable at a fixed seed.

## Editing and discovery

| Arm | How a driver can follow the request |
| --- | --- |
| Python text | Search source lines, read an annotated Python function, follow its module import, look up call sites, edit a unique substring |
| Python semantic | Search public names or IDs, inspect a function, resolve its imported callee by name, query callers and replace the implementation expression |
| AINPL text | Search per-function JSON source, inspect the caller expression, locate the record for its stable callee ID, search for calls to that ID, edit a unique substring |
| AINPL semantic | Search real Rust API symbols, read the function body, follow the callee ID directly, query callers and replace the body in the draft |

Text paths preserve the source module and public function name. Both semantic arms return opaque IDs as handles. The Python caller query resolves import bindings and call expressions from the current Python files. AINPL imports a multi-module program into a real transactional store and queries the Rust API. The reference driver starts with a “quote” search, selects the relevant public entry and learns every subsequent handle from tool replies. It knows this search strategy and the general shape of a policy edit. A participant can choose a more specific query.

During grading the AINPL runtime executes the committed candidate. The Python grader parses annotated functions with the standard AST, checks their declarations, imports and postconditions, and interprets a small subset of integer expressions. It supports the input parameter, integer literals, comparisons, conditionals, two-argument `min` and `max`, and the declared route-to-policy call. The grader never invokes candidate Python as a script, imports its modules or evaluates arbitrary expressions. This restriction limits the Python comparison to implementation strategies expressible in the fixture subset.

## Reproduction

From the repository root, build the Rust binary and run the experiment. Every run emits one JSONL result per seed, size, caller count and arm. Use `TMPDIR` or `--temp-dir` to choose the parent for short-lived working projects.

```sh
cargo build --locked
python3 -B benchmarks/discovery_test.py
result_dir=$(mktemp -d)
python3 -B benchmarks/discovery.py --seeds 19 41 --sizes 0 32 --fanouts 1 8 > "$result_dir/discovery-reference.jsonl"
python3 -B benchmarks/discovery.py --baseline unchanged --seeds 19 41 --sizes 0 32 --fanouts 1 8 > "$result_dir/discovery-unchanged.jsonl"
python3 -B benchmarks/discovery.py --baseline wrong-target --seeds 19 41 --sizes 0 32 --fanouts 1 8 > "$result_dir/discovery-wrong-target.jsonl"
```

To reproduce the token table below, add `--tokenizer ./benchmarks/cl100k_tokens.py` after preparing the pinned tiktoken 0.12.0 environment and vocabulary. Use `--trace PATH` to record every task envelope, action and reply. A short offline CI check runs all four arms in a single ambiguous fixture. [Tokenizer setup and measurement](benchmark.md#tokenizing-the-repair-exchange)

```sh
python3 -B benchmarks/discovery.py --seeds 19 --sizes 4 --fanouts 2
```

## Scoring and controls

The evaluator computes expected discounts independently from the implementation. It runs 17 input cases for each public route, covering negative inputs, both caps, adjacent values, i32 endpoints and five seed-dependent cases. The driver sees grading results only after it finishes. These held-out cases are public and reproducible in the harness. A successful candidate must also preserve every other entity, keep the target signature and contract intact, and report the exact direct caller set with no duplicates. Grades expose separate wholesale, checkout, refund, collateral, target-change and impact checks.

The reference driver passed **32 of 32** trials across two seeds, two sizes, two caller counts and four arms. All **3,536** behavioral comparisons passed. The unchanged control failed all 32 trials. The wrong-target control deliberately followed the checkout route, edited its policy and reported that policy's callers. It failed all 32 trials, regressed checkout behavior, left wholesale incorrect and preserved refund behavior. Both controls require an assessed candidate with the expected failure pattern, so a crashed harness cannot satisfy them.

The following values are total once-encoded `cl100k_base` tokens for the envelope, actions and responses. Each cell gives the minimum and maximum across seeds 19 and 41, or the single observed value when identical. The number of tool calls was constant per arm at these sizes (5 Python text, 6 Python semantic, 6 AINPL text, 5 AINPL semantic).

| Unrelated functions | Direct wholesale callers | Python text | Python semantic | AINPL JSON text | AINPL semantic |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 1 | 529 | 616–633 | 839 | 606–621 |
| 32 | 1 | 777 | 874–881 | 1,063 | 862–871 |
| 0 | 8 | 788 | 726–749 | 1,140–1,147 | 716–737 |
| 32 | 8 | 1,036 | 990–991 | 1,364–1,371 | 978–981 |

With one caller, the Python text arm used the fewest tokens. With eight callers, the semantic tools returned a compact array of handles. Text searches returned a source location and matching line for each call. Adding unrelated code increased the cost of the scripted broad search in all four arms. For seed 19, AINPL semantic rose from 621 to 862 tokens when 32 reporting functions were added at fixed fan-out, and from 621 to 737 when fan-out increased from one to eight without unrelated code. A query specific to the wholesale domain could avoid many of the reporting hits. The fixture does not measure human discovery time, production repository distributions or model success rates.

Result rows record successful search count, returned hit count, distinct entities explicitly read, caller queries, accepted writes, tool errors, action and response bytes, timing, correctness and optional tokenizer counts. Search hits count source lines in the text arms and symbols in the semantic arms. Timing includes the local adapter and Rust subprocess overhead. Some identifiers tokenize differently across seeds.

## Local model or other external driver

Run `--driver /absolute/path/to/adapter` to start a fresh JSONL participant for each trial. The initial object contains `protocol`, `arm`, `prompt`, language syntax, handle format and tool descriptions. Write one action, flush stdout, then read a reply shaped as `{"ok":true,"result":...}` or `{"ok":false,"error":"..."}`. Keep driver logs on stderr.

- Text actions are `search(query)`, `read(file)`, and `edit(file,old,new)`. Search is case-sensitive and returns records with `file`, one-based `line` and `text`. Edits address one existing source and require an unambiguous old substring.
- Semantic actions are `search_symbols(query)`, `inspect_symbol(id)`, `get_callers(id)` and `replace_implementation(id,body)`. Callers are returned as an array of IDs.
- Finish with `{"op":"finish","affected":[...]}` using caller paths for text or caller IDs for semantic tools. An optional `usage` object is recorded as driver-reported data. The harness defaults to 32 tool calls and a 120-second per-response timeout, configurable through `--max-calls` and `--driver-timeout`.
- A driver task failure produces a scored row and a nonzero exit code. Adapter executables are trusted local programs. To keep a pilot blinded, give its model only the envelope and tool feedback, start fresh histories between arms, and keep the fixture generator, reference trace and grader outside its context.

The provider-neutral executable adapter is optional. The local scripted measurements above used no model calls.
