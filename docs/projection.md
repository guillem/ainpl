# Editing functions and named types as text

A single-function projection is a complete editable view of a function record. The header carries its module, display name, stable ID, ordered parameters and return type. Subsequent lines carry contracts, the implementation and tests. For example, a function that chooses the larger of two nonnegative prices can be written as follows.

```text
prices::maximum @f_max(a: int, b: int) -> int
  requires a >= 0
  requires b >= 0
  ensures result >= a
  ensures result >= b
  ensures result == a || result == b
  = if a >= b then a else b
  test "second wins" [4,7] => 7
  test "tie" [1,1] => 1
```

Change `maximum` to rename the function. The module before `::` determines where the function lives. Keep `@f_max` when applying an edit to that record. Existing call sites refer to this stable ID. The body, clauses and tests retain their own fields after parsing, so ordinary semantic diffs can distinguish a changed postcondition from a changed implementation.

## Type declarations

A named type projection carries the module, display name, stable type ID and every constructor. The display name precedes each constructor ID. The parentheses hold its optional payload type.

```text
type main::OptionalCredit @credit_option
  Absent #absent()
  Credit #credit(int)
```

Use `project` with the type ID to retrieve the declaration. To rename the type or a constructor, edit its display name and keep the ID. Edit the declaration with the same `replace_projection` operation used for functions. For example, this request renames both the type and its payload constructor.

```json
{"op":"replace_projection","tx":"TX","id":"credit_option","text":"type main::Balance @credit_option\n  Absent #absent()\n  Amount #credit(int)"}
```

The header grammar is `type MODULE::NAME @TYPE_ID`. Each following nonblank line has the form `CASE_NAME #CASE_ID()` or `CASE_NAME #CASE_ID(PAYLOAD_TYPE)`. Constructors keep their declaration order, which determines their numeric tags in the Wasm ABI. An added or removed constructor can require changes to exhaustive matches. Changing a constructor ID replaces its identity; existing expressions and stored examples continue to refer to the old ID until edited. The replacement covers the full declaration.

Draft declarations can temporarily have no cases or an unresolved payload type. Validation checks the minimum case count, primitive payload restriction, names, ID uniqueness and affected functions before publication. JSON-quoted identifiers preserve arbitrary draft strings in headers and constructor rows.

## Agent interface

Open a transaction and request `{"op":"project","tx":"TX","id":"f_max"}` with its returned transaction ID. Edit the resulting string and send `replace_projection` with the same ID and the complete replacement text. For example, this request replaces the full record with a renamed maximum function over all signed integers and one test.

```json
{"op":"replace_projection","tx":"TX","id":"f_max","text":"prices::largest @f_max(a: int, b: int) -> int\n  ensures result >= a && result >= b\n  ensures result == a || result == b\n  = if a >= b then a else b\n  test \"second wins\" [4,7] => 7"}
```

The header ID must match the selected function. Omitting a clause or test removes it from that record. Validate the draft and inspect the semantic diff before committing. For a body-only edit, `replace_implementation` accepts just the implementation and keeps the other fields.

## Function format

- The first nonblank line is `MODULE::NAME @ID(PARAM: TYPE, …) -> TYPE`. Types are `int`, `bool` or a named type ID. Use `()` for a nullary function.
- Zero or more `requires` lines precede zero or more `ensures` lines. Keep their order within each group. Every function has exactly one `=` body line, followed by zero or more `test` lines.
- Each test line contains a JSON string name, a JSON array of typed arguments, `=>` and one typed expected value. Declared types in the header use their stable IDs. Sum values in tests use JSON objects with a constructor ID in `case` and an optional `payload`. JSON booleans are distinct from integers. Integers must fit in signed 32 bits. Use standard JSON escapes in test names, including `\n` for a newline and `\"` for a quote. A name can contain `=>` or brackets. The decoder consumes the JSON value before looking for the next field.
- Leading spaces or tabs indent a field. Blank lines and an optional final newline are accepted. Input can use LF or CRLF. The renderer emits LF, two-space field indentation and a compact test argument array.
- Each expression field occupies one physical line. In a raw field the first horizontal space after the marker is a separator. Subsequent spaces belong to the source string. Use a JSON string literal after the separator to represent an expression containing an embedded newline, another control character, or a leading double quote. For example, `  = "let x = 1\nin x + 2"` decodes to a two-line expression. Validation and publication use the same language parser and normalization as structured edits.
- Committed identifiers have the language's ASCII identifier spelling. An invalid draft identifier in the header can be represented as a JSON string. The parser preserves that string for subsequent repair and validation.

The renderer chooses the plain spelling for normal committed expressions. Parsing the result reconstructs the complete function record, including arbitrary strings in a draft, clause order, parameter order and test order. Rendering a successfully parsed input standardizes the layout. The whole-program display lists named type declarations by stable ID, then functions by stable ID, with a blank line between entities. A scoped replacement accepts one entity of the selected kind and keeps its stable ID.

## Errors and validation

A projection syntax error returns `INVALID_PROJECTION` with the physical line, a one-based UTF-8 byte column and a field such as `params`, `body`, `tests.args` or `cases.payload`. A second body line, a missing return type or a test with an out-of-range expected integer is a projection error. A well-formed body line containing `x +` decodes to that exact source string. The normal validation operation then supplies the expression diagnostic. This lets a draft hold an incomplete implementation during a multi-step edit.

Run `cargo test --locked --test projection` to check the published spelling, CRLF input, ordering, typed test values, encoded draft strings and error locations.
