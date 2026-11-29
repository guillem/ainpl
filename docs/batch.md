# Batched caller migrations

A signature migration introduces one integer input to a shared policy and updates every caller to preserve its output. The script starts a transaction, discovers the callers by ID, applies the edits individually or in one `apply_edits` request, and commits. In the repair condition it deliberately omits the last caller, validates, checks that the arity diagnostic identifies that caller, repairs it, and commits. The grader independently executes every caller and requires all four conditions to produce the same revision digest for each fan-out.

```sh
cargo build --locked
python3 -B benchmarks/batch.py --fanouts 1 8 32
```

These observations count the exact JSON Lines sent and received from begin through commit, including transaction handles and the complete diagnostics. Setup and post-commit grading are outside the measured interval. The script emits bytes, calls and elapsed milliseconds per condition. Timing depends on filesystem and cache state. This fixed script uses no model or tool menu.

| Callers | Individual calls | Batch calls | Individual wire bytes | Batch wire bytes |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 6 | 4 | 842 | 745 |
| 8 | 13 | 4 | 1,878 | 1,299 |
| 32 | 37 | 4 | 5,474 | 3,239 |

With the omitted caller at fan-out 32, individual edits took 38 calls and 5,796 bytes. Batching took 6 calls and 3,671 bytes. For a single caller in the repair condition, batching took 1,177 bytes versus 1,164 for individual edits. Grouping edits has a measurable envelope cost when few edits remain.
