# Working on AINPL

AINPL is the provisional project name. Develop a local-first toolchain for agents that people can audit and run independently of models. Treat claims about token use and correctness as hypotheses.

- Read README.md, docs/decisions.md and the specification for the component you will change. Record changes to persistent format, expression semantics and protocol in the same milestone as implementation.
- Keep logical IDs stable across edits. Store references by ID. Publish a revision only after validation under optimistic concurrency control. Keep drafts recoverable after a failed edit or commit.
- Evaluate contracts in both interpreter and Wasm, including at internal call boundaries. Report static checks, bounded or exhaustive evidence, runtime checks and open obligations precisely.
- Keep iteration order and compiled output deterministic. Use ordered collections at serialization and compilation boundaries. Add regression cases for transaction conflicts, type errors and interpreter/backend mismatches.
- Run cargo fmt --check, cargo clippy --locked --all-targets -- -D warnings, cargo test --locked, and the workflow and benchmark described in README.md. Node executes standalone Wasm during differential tests. For project browser automation, select current stable Google Chrome explicitly (Playwright channel chrome), verify its actual version and any project minimum before launching a page, and report a blocker if it is unavailable.
- Keep dependencies provider-neutral. Do not introduce paid model runs or publish the repository without explicit approval. The proposed MIT license awaits the owner's decision.
