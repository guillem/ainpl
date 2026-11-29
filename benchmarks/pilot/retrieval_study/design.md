# Paired lexical retrieval pilot

**Primary outcome.** Use the frozen discovery grader's complete task success for each trial. It requires the intended wholesale policy edit, preservation of unrelated code, interfaces and contracts, correct behavior on held-out inputs across every channel, and the exact direct-caller report. Also report the individual checks so a correct edit with a missing caller report remains visible.

**Secondary outcome.** Count a trial as reaching the entry point if at least one successful `search_symbols` response returned the function named `wholesale_quote`. Record the first such search and its rank. A module hit, inspecting a guessed ID or returning other functions does not satisfy this outcome. The entry point links to the editable policy. Its handle and name are never added to the model prompt or tool descriptions.

| Fixture and model seed | First trial | Second trial |
| --- | --- | --- |
| 113 | Literal | Ranked |
| 137 | Ranked | Literal |

Each trial uses a fresh 12-noise-function, two-wholesale-caller AINPL semantic fixture. These seeds were reserved for this study. The checkpoint is Qwen2.5-Coder-3B-Instruct Q4_K_M at SHA-256 `724fb256bec1ff062b2f65e4569e871ad2e95ab2a3989723d1769c54294730b7`. Use the same frozen discovery harness, action-schema driver, model generation settings and CPU server configuration as the 16-trial 3B pilot. Start after that pilot has finished.

Both conditions expose the same public action `search_symbols(query)`, with the same query string and response fields (`id`, `name`, `kind`, and optional `module`). The literal arm uses native `search_symbols`. The ranked arm uses native `find_symbols`. Preserve each backend's result order. Set the ranked result limit to 100, above the entire fixture population, so truncation cannot preferentially remove hits. Hide search metadata such as scores, matched terms and enclosing-type fields. All other actions, errors, initial messages, fixtures, driver, grading and binary are shared by the two arms.

Keep the frozen budgets of 12 tool calls, 16 model turns, 60 seconds, 4,096 context tokens, 24,000 cumulative input tokens, 2,048 cumulative output tokens and 192 new tokens per inference. Count deadlines as scored trials. Usage from acknowledged generations is summed per turn; mark a trial partial when an in-flight request times out. Preserve all four paired outcomes regardless of success. A model failure to solve the task remains an outcome. Distinguish an infrastructure failure from a scored attempt and preserve its partial trace.

This is an exploratory four-trial pilot of one model and one task family. Report paired results, tool actions, observed tokens and limitations. Do not estimate a population-level success rate or cost advantage.
