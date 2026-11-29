# Comparing a Python language server and an editable AINPL projection

Two additional arms use the same seeded wholesale discount task, generated source graph, caller-report requirement and behavioral oracle as the original four discovery arms. They test two practical alternatives. An existing language can offer semantic navigation through an editor protocol, and a structured program can offer a compact editable file view. [Original discovery experiment](discovery.md)

## The tools behind each arm

**Python with Pyright.** The harness launches the pinned Microsoft Pyright language server over stdio against the generated, importable Python project. It initializes the workspace, requests workspace diagnostics, and waits for every authored file to be indexed before starting the participant. The driver discovers quote entry points with `workspace/symbol`. Two `textDocument/prepareCallHierarchy` requests lead to `callHierarchy/outgoingCalls` at the chosen entry and `callHierarchy/incomingCalls` at the policy. The caller report uses the server's actual resolutions. The adapter returns compact project-relative locations. It reads the selected file, applies the unique source edit, and synchronizes opened and edited documents with LSP notifications. The source and hidden cases are then graded by the same restricted Python evaluator as the other Python arms. [Pyright 1.1.408 server implementation](https://github.com/microsoft/pyright/blob/1.1.408/packages/pyright-internal/src/languageServerBase.ts) · [Language Server Protocol 3.17](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/)

**AINPL with compact editable files.** The Rust API renders each committed function with `project` into a per-function `.ain` file that includes its signature, stable ID, contracts and implementation. The driver uses the same case-sensitive line search, file read and unique-substring edit as the other text arms. Since declarations and calls both contain the stable ID, one search can find the policy and its callers. The adapter applies edited files through `replace_projection` and commits the draft. The Rust interpreter executes the held-out cases. Exporting the initial projection is fixture setup, while the driver sees only its searches and reads. [Projection and semantic API](interface.md)

The reference driver makes five tool calls in each arm. It starts from the business term “quote” and receives each target handle from a tool response. The optional external driver sees the same issue, its arm-specific tool descriptions and corresponding tool outputs. Each trial uses a fresh project, and Pyright starts a fresh server and workspace index in every Python LSP trial.

## Reproduction

Use Python 3.9+, a built Rust binary and a compatible Node installation for the Pyright arm. These measurements used Node 26.13.1 and Pyright 1.1.408 on macOS ARM64. Only optional server installation needs the npm registry. Runtime communication uses local stdio and source files. Prepare the optional tokenizer when reproducing token counts. [Tokenizer setup](benchmark.md#tokenizing-the-repair-exchange)

```sh
cargo build --locked
lsp_env=$(mktemp -d)
npm install --prefix "$lsp_env" --ignore-scripts --no-fund --no-audit --save-exact pyright@1.1.408
lsp_server="$lsp_env/node_modules/.bin/pyright-langserver"
python3 -B benchmarks/lsp_compare.py --server "$lsp_server" --tokenizer ./benchmarks/cl100k_tokens.py > "$lsp_env/reference.jsonl"
python3 -B benchmarks/lsp_compare.py --server "$lsp_server" --baseline unchanged > "$lsp_env/unchanged.jsonl"
python3 -B benchmarks/lsp_compare.py --server "$lsp_server" --baseline wrong-target > "$lsp_env/wrong-target.jsonl"
```

The defaults are two seeds (19, 41), unrelated function counts 0 and 32, and wholesale caller counts 1 and 8. Select a single arm with `--arms python-lsp` or `--arms ainpl-projection`. The projection arm runs with only the local Rust build and standard Python. Use `--temp-dir` to choose a scratch parent. A short CI check runs both arms without a tokenizer.

```sh
python3 -B benchmarks/lsp_compare.py --server "$lsp_server" --seeds 19 --sizes 4 --fanouts 2
```

Use `--trace PATH` to retain agent-visible messages. With `--driver /absolute/path/to/adapter`, the participant communicates using the discovery JSONL convention and finishes with an array of caller paths. The Python LSP arm exposes `search_symbols(query)`, `callees(location)`, `callers(location)`, `read(file)` and `edit(file,old,new)`. A location is the returned record containing file, zero-based line and character. The compact projection uses `search(query)`, `read(file)` and `edit(file,old,new)`. The harness applies the common call and response-time limits. [External driver protocol](discovery.md#local-model-or-other-external-driver)

## Measured results

All **16 reference trials** passed all checks, including **1,768 scalar comparisons**. All 16 unchanged and all 16 wrong-target trials failed with the expected behavior and collateral-change outcomes. The original four arms and their commands remain available for matched runs.

The table gives total once-encoded `cl100k_base` tokens for the task envelope, driver actions and replies. Ranges are the minimum and maximum across the two seeds. The Python text and AINPL JSON text columns are the matched results from the discovery experiment. Both new arms ran the identical seeded cases.

| Unrelated functions | Direct callers | Python text | Python LSP | AINPL JSON text | AINPL compact text |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 1 | 529 | 541 | 839 | 679–693 |
| 32 | 1 | 777 | 749 | 1,063 | 1,054–1,064 |
| 0 | 8 | 788 | 793 | 1,140–1,147 | 973–980 |
| 32 | 8 | 1,036 | 1,001 | 1,364–1,371 | 1,341–1,358 |

For the smallest fixture, exposing a real Python language server cost 12 more tokens than Python file search. With 32 unrelated functions and eight callers, its 1,001 tokens were below Python file search (1,036) and above the Python AST adapter (990–991) and native AINPL interface (978–981). Exporting AINPL to editable compact text reduced payload in the smallest fixture. At 32 unrelated functions and one caller it came within nine tokens of JSON. The compact search returns an entire declaration line for each reporting-function name match, while the JSON file search returns a short name field. A more concise source format can still produce expensive search results.

Server transport and model-facing payload are measured separately. For seed 19 at 32 unrelated functions and eight callers, the Python LSP driver exchanged 2,892 action and response bytes and received a 905-byte initial envelope. The local editor adapter sent 3,574 bytes and received 20,797 bytes of framed JSON-RPC in that run, including initialization, index notifications and shutdown. Transport sizes and initialization times depend on temporary paths, host configuration and diagnostics. The result rows include the observed server banner, LSP methods, framed byte counts, cold initialization time and interaction time. The absolute paths, workspace log messages and diagnostic notifications stay behind the editor adapter.

These observations concern a scripted discovery sequence using a fixed public vocabulary. They quantify representation, lookup and reporting costs. An actual model may pick a different query, retrieve extra context or need repairs.
