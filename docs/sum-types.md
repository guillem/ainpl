# Distinguishing a missing credit from a zero balance

A lookup can return no account, an account with zero credit, or an account with a positive balance. The example declares `credit_option` with cases `absent` and `credit(int)`. A second type, `credit_result`, carries either an integer credit or a Boolean reason. The function `classify` converts between these two types and uses a postcondition to check the error value. [Example program](../examples/sums.json)

```sh
cargo build --locked
target/debug/ainpl --store credit.ain init
target/debug/ainpl --store credit.ain import examples/sums.json
target/debug/ainpl --store credit.ain run lookup -1
target/debug/ainpl --store credit.ain run lookup 0
target/debug/ainpl --store credit.ain run classify '{"case":"credit","payload":0}'
target/debug/ainpl --store credit.ain get_impact '{"id":"credit_option"}'
```

The two lookups return `{"case":"absent"}` and `{"case":"credit","payload":0}`. Classification returns `{"case":"ok_credit","payload":0}`. Changing the input type can affect `lookup`, `classify` and their transitive caller `read`. Requesting context for `classify` includes both named declarations.

## Edit a declaration

Start a transaction and retrieve the current type with `inspect_symbol`. Use `update_type_cases` to append a nullary case such as `{"id":"pending_credit","name":"Pending"}` to the existing `credit_option` cases. Validation points to the incomplete match in `classify` and lists the missing case ID. The same draft can be repaired with `replace_implementation` by adding the arm `#pending_credit() => #invalid(true)`. Committing publishes the declaration and its repaired consumer together. The previous revision retains its own cases and compiled behavior.

Type and constructor IDs appear in expressions, signatures, stored tests and JSON arguments. Renaming a type or case changes its display name. A host that calls the Wasm exports directly uses the tag layout for the selected revision. Each case supports zero or one primitive payload. Parametric and nested types remain open design questions. [Language and ABI](language.md) · [Agent operations](interface.md) · [Revision format](architecture.md)
