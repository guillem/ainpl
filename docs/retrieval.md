# Retrieving symbols from short phrases

An agent searching for “shared policy for wholesale quotes” can land on a public quote entry and follow its call to the policy. A literal substring search needs the words to occur contiguously in an ID or name. The additive `find_symbols` operation compares individual words and returns ranked descriptors with matching evidence.

```json
{"op":"find_symbols","query":"shared policy for wholesale quotes","limit":3}
```

Each hit contains `id`, `name`, `kind`, integer `score` and `matched_terms`. Members include their module ID, and a constructor additionally includes its owning type ID in `type`. The optional `module` parameter is a stable module ID. A scoped query searches that module's functions, types and constructors. Unscoped queries also include modules and primitive types. The API defaults to ten hits. A zero limit, an empty or punctuation-only query, or zero word overlap yields an empty result.

## Ranking

1. Split on non-ASCII-alphanumeric separators, including underscores. Within each run, split at lower-to-upper case transitions and acronym boundaries such as `HTTPServer`. Lowercase each word and deduplicate it.
2. Apply a small English plural normalization to words in both queries and symbols. Examples include `quotes` → `quote`, `policies` → `policy`, and `boxes` → `box`. This heuristic covers regular suffixes and can conflate unrelated spellings.
3. For each unique query term, award two points if it appears in the symbol's own ID or name. Award one point when it appears only in an enclosing module or type name or ID. A case-insensitive exact match to the full trimmed ID or name receives an additional `2 × number_of_query_terms + 1` points, which puts exact matches first.
4. Return positive matches by decreasing score, breaking ties by ascending stable ID. Show matched normalized terms in sorted order. For example, `wholesale_quote` receives four points for the direct terms `wholesale` and `quote` in the request above.

The algorithm scans symbol metadata in one program snapshot. Its scores are lexical relevance estimates on identifiers and enclosing declarations. It needs no index, embedding service, language model or network connection. The literal `search_symbols` operation keeps its existing behavior.

## Calibration

The benchmark evaluates the actual JSONL operations on the seeded [discovery fixture](discovery.md). It uses five calibration seeds (19, 41, 59, 73, 97), three unrelated-function counts (0, 32, 128), and four direct wholesale callers. The seeds shuffle opaque IDs and policy assignments. Public entry names remain familiar across seeds. The fixed questions and relevant entity sets appear in `benchmarks/retrieval.py`. The two interfaces receive the same queries and scope. The benchmark truncates literal results to the same top-k cutoff used by the ranked query.

```sh
cargo build --locked --offline
cargo test --locked --offline --test search
python3 -B benchmarks/retrieval.py
```

For per-query first relevant ranks, displayed handles and expected targets, use `--details PATH`. The summary reports total compact JSON bytes of the displayed result arrays, excluding requests, the response envelope and line terminators. Run a short smoke check with `python3 -B benchmarks/retrieval.py --seeds 19 --sizes 0`.

Each cell below gives **first-place hits / top-three hits** across 15 graphs. A hit requires an explicitly labeled relevant entity. The same wholesale phrase is scored once for a public entry and separately for the hidden implementation. This distinction matters because the public entry's name identifies the business channel while the shared policies have seed-shuffled, channel-neutral names. This approach to evaluating ranked lists against fixed relevance judgments follows the test-collection principle used by TREC. [NIST TREC evaluation overview](https://trec.nist.gov/overview.html)

| Relevant target and query | Literal | Ranked |
| --- | ---: | ---: |
| Wholesale entry, “shared policy for wholesale quotes” | 0 / 0 | 15 / 15 |
| Checkout entry, “find quotes for retail checkout” | 0 / 0 | 15 / 15 |
| Refund entry, “calculate quotes for refunds” | 0 / 0 | 15 / 15 |
| Any partner entry, “partner allowances” | 0 / 0 | 15 / 15 |
| Any of the three pricing policies, “discount limits” | 0 / 0 | 15 / 15 |
| Actual hidden wholesale policy, same wholesale phrase | 0 / 0 | 0 / 0 |
| Wholesale entry, underspecified “quote” | 0 / 5 | 0 / 5 |
| Known exact public name | 15 / 15 | 15 / 15 |
| Known exact logical ID | 15 / 15 | 15 / 15 |

Both interfaces returned an empty result on all 15 no-overlap queries (“ultraviolet parakeets”). With the single word “quote”, the two methods had identical hits while the displayed result arrays totaled 3,898 bytes for literal search and 5,518 bytes for ranked search. The evidence fields cost bytes even when ordering yields no benefit.

These measurements address the first lookup in one family of synthetic programs. Successful entry retrieval supplies a place to inspect next. Establishing which policy controls a channel still requires following the call, and completing an edit still requires discovery of affected callers, a valid change and behavioral checks. No model performed an edit in this calibration.
