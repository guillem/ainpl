# Matched pilot of literal and ranked symbol lookup

Qwen2.5-Coder-3B-Instruct completed **0 of 2 repairs in each condition**. On both seeded projects its first ranked search put the public wholesale entry function first. Literal search returned no matches in either trial. Both ranked trials reached the entry function and then edited it instead of following its call to the policy function. These four observations cover one model, one task family and a 60-second budget. [Preregistered endpoints, schedule and budgets](../benchmarks/pilot/retrieval_study/design.md)

## Outcomes

The primary outcome required the intended policy edit, preserved interfaces and unrelated code, correct behavior on held-out inputs and an exact direct-caller report. The secondary outcome required a search result containing the function named `wholesale_quote`. Each row is one independently initialized trial. The table follows execution order. [All four grades and individual checks](../benchmarks/pilot/retrieval_study/recorded/results.jsonl)

| Seed | Lookup | Complete repair | First entry hit | Held-out values passed | Tool calls (search / write) | Model turns | Input / output tokens | End |
| --- | --- | --- | --- | --- | --- | ---: | --- | --- |
| 113 | Literal | No | None | 54/68 | 9 (9 / 0) | 9 | 4,329 / 229 | Deadline |
| 113 | Ranked | No | Call 1, rank 1 | Draft failed validation | 5 (1 / 2) | 5 | 3,820 / 183 | Deadline |
| 137 | Ranked | No | Call 1, rank 1 | Draft failed validation | 4 (1 / 1) | 5 | 3,691 / 152 | Model finished |
| 137 | Literal | No | None | 50/68 | 9 (9 / 0) | 9 | 4,329 / 229 | Deadline |

All four trials started with the query `discount-discovery-v1 wholesale quotes policy`. The two literal trials spent every call searching and produced no edits. Each preserved collateral code, the target interface, checkout behavior and refund behavior. Both failed the target-change, wholesale-behavior and caller-report checks. The values that passed reflect the original fixture's behavior.

Both ranked trials received ten results from the initial search, inspected `wholesale_quote` and saw its call to the policy. Seed 113 used unsupported `? :` syntax twice in the entry function. Its caller lookup reported the first parse error. Seed 137 queried the entry function's callers, received an empty list and submitted a conditional with assignments in its branches. Validation reported an expected `else`. Neither draft passed static validation, so the grader could not execute its held-out inputs. The model reported an empty affected list for seed 113 and only the entry function for seed 137. [Full model turns and tool replies](../benchmarks/pilot/retrieval_study/recorded/transcripts.json.gz)

The token columns sum acknowledged model generations. Each of the three deadline trials had an in-flight request whose final token count was unavailable. Seed 137 ranked has complete usage. The two pairs show that ranked lookup exposed the entry for this query and checkpoint. They provide no estimate of general repair success or token savings.

## Method and provenance

The design was recorded before inference at `c585f5c`. Seeds 113 and 137 had never been used for model trials and are absent from the reported scripted search calibration. A preliminary scripted invocation included seed 113 before reservation. Its output was never inspected or used for tuning. The trials ran after completion of the earlier 16-trial pilot, in counterbalanced order.

Both conditions expose one action named `search_symbols`, with identical initial messages and action schemas. Literal lookup uses the original native operation. Ranked lookup calls `find_symbols` and preserves its ordering. Both expose the same `id`, `name`, `kind` and optional `module` fields. The ranked limit of 100 exceeds the population of either fixture. Every other operation uses the same implementation.

After the two seed 113 trials, the collection script stopped while recording a failed-validation grade. It expected the individual checks present on valid drafts. Both model and tool transcripts had already been saved. Replaying seed 113 ranked against the frozen binary reproduced every tool reply and the final `VALIDATION_FAILED` with `E_PARSE` at `body@15`. Its interaction and wall times could not be recovered and are stored as null. The server restarted with the same flags for seed 137. All four trials used the original frozen interaction adapter, and each ran inference once. The archive includes the original collection code and both versions' hashes. [Original observer source](../benchmarks/pilot/retrieval_study/recorded/initial-observer.json.gz) · [Model, binary and harness provenance](../benchmarks/pilot/retrieval_study/recorded/metadata.json)

## Reproduce

The archived inputs contain the original discovery generator, tool driver and held-out grader as UTF-8 source, verified against the original pilot's SHA-256 manifest on extraction. The two conditions run against the same AINPL executable built at `b65bed23aa9a2a422786c2e164eb2df6040b0579`. The server uses one CPU inference slot, six CPU threads, a 4,096-token context, a driver request of `cache_prompt: false` and the frozen per-turn sampling settings. Each trial gets a fresh store and driver conversation.

The following commands verify the archived model and tool logs, compare turn-level token counts, replay every tool reply and regrade the outcomes with a local AINPL build.

```sh
cargo build --locked --offline
python3 -B benchmarks/pilot/retrieval_study/verify.py --regrade target/debug/ainpl
```

A new inference run requires the locally installed checkpoint and matching `llama-server` build. Supply a fresh external output directory, the repository revision of the executable under test, and its digest. Use the executable and checkpoint digests in the recorded metadata to reproduce the measured configuration.

```sh
python3 -B benchmarks/pilot/retrieval_study/collect.py \
  --binary "$AINPL_BIN" --binary-sha256 "$AINPL_SHA256" --binary-revision "$AINPL_REV" \
  --model "$LOCAL_3B_GGUF" --output-dir "$PILOT_DIR/retrieval-repeat"
python3 -B benchmarks/pilot/retrieval_study/verify.py "$PILOT_DIR/retrieval-repeat" --regrade "$AINPL_BIN"
```
