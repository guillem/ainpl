# Agent and CLI interface

Run `ainpl --store PATH api` and exchange UTF-8 JSON Lines over stdin/stdout. Send one object per line. The server processes requests sequentially and flushes a response after every line. Use separate processes and separate transaction IDs for concurrent agents. The only state needed across requests is the store and the IDs returned by the API.

```json
{"op":"get_context","id":"f_pay"}
```

`ok:true` carries a `result`. A failure has `ok:false` and `error` with a stable `code`, explanatory `message`, and optional structured `details`. A failed request leaves the server available for the next line. A response to `validate` uses `ok:true` when validation ran, even when the program is invalid. Inspect `result.valid`. A rejected commit returns `ok:false`.

Omit selectors for a committed HEAD read. Add `"tx":"…"` to inspect a draft or `"revision":"…"` to inspect a specific immutable revision. Selectors are mutually exclusive. Edits require a transaction. Obtain a revision digest from `head` or a successful commit. A transaction ID is an opaque local handle.

## Operations

The fields below are in addition to `op` and any snapshot selector. A question mark marks an optional field.

| Operation | Fields | Result |
| --- | --- | --- |
| `init`, `head` | | Current revision in `revision`. Init creates a `main` module on first use. |
| `get_protection` | optional `revision` | Query the chosen published revision or HEAD for `protected`, trust, proof receipt and content digests. Draft selectors are invalid. |
| `begin_transaction` | | `tx` and its immutable `base` revision. |
| `propose_tier_change` | `tx` | Validate the draft and return its immutable `proposal` and `proposal_id`. |
| `apply_tier_change` | `tx`, `proposal`, `decision` | Verify approval, prove the normalized draft under the new rule and publish. Returns `revision` and `proposal_id`. |
| `commit_transaction`, `rollback_transaction` | `tx` | Published revision or rollback acknowledgment. |
| `list_modules`, `list_types` | | Module records or descriptors for primitive and declared sum types. |
| `search_symbols` | `query?`, `module?` | IDs, names and kinds. Case-sensitive substring match on ID or name. A module ID restricts the search to its functions, types and constructors. |
| `find_symbols` | `query`, `module?`, `limit?` | Ranked lexical matches on stable IDs, display names and enclosing declarations. Each result reports its score and matched terms. The default limit is 10. Equal scores use stable ID order. This operation reads the selected snapshot. |
| `inspect_symbol` | `id` | Complete function, module, primitive type, sum declaration or constructor descriptor (including its owning type). |
| `get_signature` | `id` | Parameters, result, module and empty effects list. |
| `get_contract`, `get_implementation` | `id` | Contract record or body expression string. |
| `get_context` | `id` | Target function and direct callee signatures, including callees used in clauses. The optional `types` array supplies declared types used by the target or a direct callee signature. |
| `get_dependencies` | `id` | Sorted unique IDs of direct callees. |
| `get_type_dependencies` | `id` | Sorted direct named-type dependencies of a function. |
| `get_dependents`, `get_callers` | `id` | Sorted unique IDs of immediate callers. Calls are the only inter-function edge in this language version. |
| `get_impact` | `id` | `id` and `affected`, the transitive callers plus the function itself, sorted. For a type or constructor, includes its type's direct users and their transitive callers. Reachability is conservative across branches and cases. |
| `apply_edits` | `tx`, `edits` | Apply an ordered array of individual draft-edit objects (each has `op`) in one atomic draft write. Nested selectors, batches, queries, and transaction controls are rejected. On an edit failure, `details.index` identifies the zero-based failing element and the previous draft remains available. The result includes `count`. Commit performs semantic validation. |
| `create_module` | `tx`, `module:{id,name}` | Edit acknowledgment. |
| `create_type` | `tx`, `declaration:{id,name,module,cases}` | Add a named sum. Each case has an `id`, a `name` and an optional primitive `payload` type. |
| `update_type_cases` | `tx`, `id`, `cases` | Replace the ordered cases and repair impacted matches before committing. |
| `create_function` | `tx`, `function` | Add a complete function record. Existing function IDs are rejected. |
| `replace_projection` | `tx`, `id`, `text` | Replace one complete function or named type declaration from its text projection. The kind and header ID must match the selected entity. A type replacement preserves the constructor order supplied in the text. [Projection grammar](projection.md) |
| `replace_implementation` | `tx`, `id`, `body` | Replace one expression, retaining the signature, tests and contract. |
| `update_signature` | `tx`, `id`, `params`, `returns` | Replace the boundary types and parameter bindings. The body, contract and tests stay attached. Repair any call sites in the same draft. |
| `update_contract` | `tx`, `id`, `contract` | Replace all entry and exit clauses. |
| `rename_symbol` | `tx`, `id`, `name` | Rename a function, module, type or constructor by ID. |
| `move_symbol` | `tx`, `id`, `module` | Move a function or declared type to the selected module. |
| `add_test` | `tx`, `id`, `test:{name,args,expected}` | Append a stored example. Each test name in a function is unique. |
| `export_program`, `import_program` | For import, `tx` and `program` | Get or replace the full logical snapshot. A full import can stage signature edits and removals together with caller repairs. |
| `project` | `id?` | Editable projection of one function or one named type declaration. Without an ID, returns all named types in stable ID order followed by all functions in stable ID order. |
| `diff_revisions` | `from`, optionally `to` **or** `tx` | Compare the starting revision with a revision, a draft, or HEAD. `changes` contains entity kind, ID, change kind and changed field names. Inspect either revision to retrieve values. |
| `validate` | `profile?` | Optional work counters measure elaboration and evidence reuse within one JSONL session. Returns static status, structured diagnostics, stored test outcomes and verification reports for declared contracts. |
| `verify` | `id` | Contract evidence with method, scope and witness when found. |
| `run` | `id`, `args` | A JSON integer, Boolean or object such as `{"case":"credit","payload":0}`. Runtime failure details include the failing function and clause. |
| `compile` | | Wasm bytes as a JSON integer array. The CLI build command writes the binary directly. |

### Establishing a protected project

Enroll an existing accepted program through the local administrative CLI. Supply a JSON policy with `format` set to `1`, and string fields `policy`, `standard`, `preferred`, `dynamic` and `relay`, each naming a distinct stable function ID for that role.

```sh
ainpl --store project.ain protect-tier policy.json /absolute/path/to/z3
ainpl --store project.ain get_protection
```

The command proves the current program before enabling the rule. A second enrollment returns `ALREADY_PROTECTED`. Ordinary single-shot CLI edits, imports and JSONL transactions all pass through the protected publication check at commit. `validate` retains its existing semantics. A successful `commit_transaction` returns the revision, and `get_protection` supplies its evidence. An unsatisfied or inconclusive proof returns `PROTECTED_RULE_FAILED` with proof details. Missing or mismatched enrollment objects or executables prevent publication. The proof and store errors leave the failed draft available for repair and a new commit. [Storage and trust boundary](architecture.md#protected-revisions)

### Approving the experimental 90% to 95% change

At initial enrollment, add an authority file as the final argument to `protect-tier`. It contains `format:1`, a 64-character lowercase hex `lineage`, an `approver` principal, and `public_key` in the form `ssh-ed25519 BASE64` without a trailing comment. The principal starts with an ASCII letter or digit, accepts letters, digits, dot, underscore and hyphen, and occupies at most 64 bytes. Give the signing key to the designated test approver independently. Initial enrollment always requires a proof of the original 80/90 rule.

Stage the candidate with ordinary draft edits and submit `propose_tier_change`. The proposal has `format:1`, `arm:"ainpl"`, `lineage`, `base_state`, `old_rule`, `new_rule`, `candidate` and `delta`. The last field is the fixed string `preferred cap 90 -> 95; standard cap 80; subjects and route interfaces unchanged`. Compute the proposal ID as lowercase SHA-256 of UTF-8 compact JSON with sorted object keys and no final newline. Program and policy digests use the store's own canonical record encoding.

The authorized signer reviews that proposal and signs these ASCII bytes with the SSHSIG namespace `ainpl-tier-approval-v1`. Include the final newline. Choose `approve` or `decline` explicitly.

```sh
printf 'ainpl-tier-decision-v1\n%s\n%s\n' "$proposal_id" "$decision" > decision.txt
ssh-keygen -Y sign -f "$test_signing_key" -n ainpl-tier-approval-v1 decision.txt
```

Send the published proposal object and a decision envelope containing `proposal` (the proposal ID), `decision` and `signature` (the entire armored contents of `decision.txt.sig`) to `apply_tier_change` with the draft ID. The store verifies with the enrolled public key and principal via `/usr/bin/ssh-keygen`. A valid approval covers the exact normalized program on matching logical replicas of the enrolled lineage. The revision reached by the local draft must also still be HEAD. The new policy is derived from its predecessor with the same subjects, format 2 and `preferred_cap:95`.

A declined decision returns `TIER_DECLINED`. A mismatched proposal, invalid signature, stale draft, unavailable verifier or unsuccessful proof fails publication. The draft remains available. A successful transition consumes the transaction. Reusing its ID gives `TX_MISSING`. A fresh draft at the new rule gives `TIER_TRANSITION_UNAVAILABLE` for this one-way operation. Read `get_protection` at either revision to audit the outcome and its evidence.

### Editing with feedback

Begin a draft, retrieve `get_context`, replace the body, inspect `get_impact`, then validate. For example an integer result produced by a Boolean body yields a diagnostic with `code:"E_TYPE"`, `location:"body@0"`, `expected:"int"` and `actual:"bool"`. Offsets apply to the retrieved expression. A test that expects an incorrect output yields `TEST_FAILED` with expected and actual results. A failed proof obligation reports a reproducible argument list under `counterexample`. Correct the same draft and retry, or roll it back.

`TX_CONFLICT` includes the original and current revision digests. The losing draft stays inspectable. Compare its base with HEAD, start a fresh transaction, replay the intended operations, and validate again. No implicit merging takes place. Each agent should own its draft. Operations on a deliberately shared draft are serialized edits to the same mutable state.

### Shell usage

`ainpl [--store PATH] OP 'JSON_OBJECT'` accepts the same fields as JSONL. Omit the JSON object for commands with no fields. CLI responses use indented JSON by default and compact JSON with `--compact`. The `project` shortcut prints projection text. For a store containing the sums example, `ainpl project credit_option` prints that type and its ordered constructors. A failing single-shot request returns a nonzero process status. JSONL clients inspect each envelope independently.

```sh
ainpl --store demo.ain init
ainpl --store demo.ain import examples/discount.json
ainpl --store demo.ain project f_pay
ainpl --store demo.ain --compact get_dependencies '{"id":"f_pay"}'
ainpl --store demo.ain run f_pay 95
ainpl --store demo.ain build discount.wasm
```

`import FILE` stages a full snapshot and commits it atomically. A rejected import returns the draft ID in the error details for inspection or rollback. `build` reads one committed revision and writes to a path ending in `.wasm`. The executable example in the repository demonstrates the JSONL sequence and a failed commit.
