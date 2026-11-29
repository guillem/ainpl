# Language and execution model

A module contains functions with declared parameter and result types. An implementation is a single expression. Functions call each other by stable ID. Display names can change independently. The two primitive type IDs are `int` (signed 32-bit integer) and `bool`. A named sum type has its own stable type ID and a finite, ordered set of constructors. In JSON, pass an integer, a literal Boolean, or a constructor object. A function has one result.

Consider a maximum function with parameters `a: int` and `b: int`.

```text
if a >= b then a else b
```

Its postconditions can require both `result >= a && result >= b` and `result == a || result == b`. If its ID is `max2`, a caller can compute `let v = @max2(x, 0) in v * 2`. The postconditions attach to the function record separately from the body.

## Grammar

```ebnf
expr       = disjunction ;
disjunction = conjunction { "||" conjunction } ;
conjunction = equality { "&&" equality } ;
equality   = comparison { ("==" | "!=") comparison } ;
comparison = sum { ("<" | "<=" | ">" | ">=") sum } ;
sum        = product { ("+" | "-") product } ;
product    = prefix { "*" prefix } ;
prefix     = ("!" | "-") prefix | atom ;
atom       = digits | "true" | "false" | variable
           | "(" expr ")"
           | "@" identifier "(" [expr { "," expr }] ")"
           | "#" identifier "(" [expr] ")"
           | "match" expr "{" arm { "," arm } "}"
           | "let" binding "=" expr "in" expr
           | "if" expr "then" expr "else" expr ;
arm        = "#" identifier "(" [binding] ")" "=>" expr ;
identifier = (letter | "_") { letter | digit | "_" } ;
```

ASCII whitespace separates tokens. A binding is an identifier excluding `if then else let in true false result`. Functions may use any valid entity ID after `@`. A variable names a binding, with `result` additionally available to postconditions. An integer literal uses decimal digits with an optional minus, with range −2³¹ to 2³¹−1. Negation of an expression is also available. The checker limits each expression to 65,536 bytes, 4,096 tokens and 48 levels of nesting or tree height, returning an error when a limit is exceeded.

All binary operators associate to the left. `if` and `let` extend as far to the right as their enclosing expression allows. Enclose either in parentheses to combine its entire result with another operand. The canonical expression printer fixes spacing, removes redundant parentheses, and normalizes signed literals. Diagnostic positions refer to zero-based UTF-8 byte offsets in the specified expression field of the queried revision or draft.

## Static rules and evaluation

| Construct | Type and behavior |
| --- | --- |
| `+`, binary `-`, `*`, unary `-` | Integer operands and result. Arithmetic wraps modulo 2³². Unary minus of the minimum integer returns the minimum integer. |
| `< <= > >=` | Signed integer comparison yielding a Boolean. |
| `== !=` | Both operands have the same type. Comparison yields a Boolean. |
| `! && \|\|` | Boolean operands and result. `&&` evaluates its right operand only when its left operand is true. `\|\|` evaluates its right operand only when its left operand is false. |
| `if` | The condition is Boolean. Both branches must have the same type. Only the selected branch executes. |
| `let` | Evaluate the initializer once, infer its type, bind its value for the body, then return the body's value. A nested binding may shadow an outer binding. The initializer sees the outer scope. |
| Call | The ID must resolve and arguments must match the declared arity and types. Evaluate the arguments left to right. The result type is the callee's declared return type. |

Bindings are immutable. Every expression has one inferred type checked against its use. Named types use nominal identity, so two declarations with the same constructor shapes remain distinct. Functions declare their boundary types explicitly. The only external inputs to a function are its arguments. There are no imports, mutable state, implicit coercions, recursion, division, floating point, or AI runtime in version 1. The static call graph includes calls in every body and clause, even calls beneath a conditional. A cycle anywhere in this graph is a validation error.

## Flat sum types

A named declaration has at least one constructor. Each constructor carries either no value or one primitive `int` or `bool`. Both the type and its constructors have stable logical IDs; the language resolves `#` references by constructor ID. A signature uses the type ID. Parameterized, nested and recursive sum declarations are outside the current fragment.

For a type `maybe_int` with a nullary constructor `none` and an integer constructor `some`, `#some(17)` produces the external value `{"case":"some","payload":17}`. The empty case is `#none()`, with JSON value `{"case":"none"}`. A distinct result type could use `#ok(42)` and `#err(false)`. Option and Result shapes use ordinary user declarations.

```text
match optional { #none() => 0, #some(n) => n }
```

The match evaluates its subject once, then runs exactly the arm for its constructor. Every constructor must occur exactly once and all arm expressions must have the same inferred type. An arm for a payload constructor binds the payload only within that arm; an arm for a nullary constructor takes no binding. Arms may appear in any order, and a binding may shadow an outer name. Construction and matching are allowed in bodies and contract clauses. Equality of two values of the same sum type compares their tags and primitive payload values. Arithmetic and ordering still require integers.

The contextual `match` form preserves older variable bindings named `match`, including subtraction such as `match - 1`. A parenthesized subject always starts the new form. Diagnostic codes include `E_CONSTRUCTOR`, `E_CONSTRUCTOR_ARITY`, `E_MATCH_TYPE`, `E_MATCH_CASE`, `E_PATTERN_ARITY`, `E_MATCH_DUPLICATE` and `E_MATCH_MISSING`. The latter lists uncovered constructor IDs.

## Contracts and evidence

`requires` and `ensures` each contain an ordered list of Boolean expressions. At every call, evaluate preconditions in order. A false clause traps. When entry succeeds, evaluate the body once, bind its value to `result`, and evaluate postconditions in order. The interpreter names the clause that failed. WebAssembly traps at the same check. A call inside a contract invokes its own entry and exit checks.

The verification claim covers a function invocation. For each well-typed input, evaluating its entry clauses must either cleanly reject it at its own false precondition or admit it. An admitted invocation must finish with all checks satisfied, including checks in callees. A callee's failure while evaluating an entry clause also witnesses failure of this obligation.

| Evidence | Interpretation |
| --- | --- |
| Static validation | Establishes expression types, call resolution, arities, acyclicity and purity within this language. |
| `proven` | For an eligible call-free function, the verifier enumerated **every** input under the checked interpreter semantics. The limit is eight parameters and 256 total tuples. Parameters may be Boolean or a sum made entirely of nullary cases and Boolean payloads. Each nullary case contributes one value and each Boolean payload contributes two. This includes the one empty tuple for a nullary function. The finite conjunction establishes the claim by exhaustion. `vacuous: true` means all inputs were rejected at entry. |
| `disproven` | The attached argument tuple reproduces a failed obligation. The diagnostic names the failed function and clause. |
| `unverified` | A general function may be checked on stored test inputs and deterministic boundary samples. Successful samples provide empirical evidence only. A resource limit also leaves the claim open and appears under `incomplete`. |
| `no_contract` | The function declares no clauses. Its callees may still enforce their own contracts. |

For completed verification runs, `inputs_examined` counts attempted inputs and `inputs_admitted` counts inputs that passed the entry requirements. On early failure, `inputs_completed` counts successful invocations before the witness or resource limit. Testing an expected value is a separate check on a specific example. A successful static check, a passed example, a runtime guard and an exhausted finite domain each convey different evidence. The methods are `exhaustive_boolean_domain` for all-Boolean parameter lists (including zero arguments) and `exhaustive_finite_domain` when a named sum participates. An integer or integer payload, a larger domain or a function call uses sampling. Finite-domain proofs trust the parser, type checker and interpreter. Version 1 has no independently checked proof certificate.

## Compilation, execution and interoperability

The lexer and precedence parser produce expression trees. Elaboration resolves identifiers to slots and calls to function indices, checks types, gathers dependency edges and lowers branches to a structured stack instruction sequence. A graph pass rejects call cycles. The interpreter executes checked instructions with explicit frames and an operand stack. Its per-invocation budget is one million instructions across all frames. An exhausted budget returns `E_FUEL`. WebAssembly execution follows the host engine's resource limits.

The backend emits a core Wasm binary through the `wasm-encoder` crate. Modules export one function per stable ID, ordered by ID. Primitive arguments and return values use the core `i32` ABI. A Boolean value crosses the ABI as 0 or 1, and any other Boolean argument traps at entry. The module uses structured control flow, integer operations, function calls, and locals. There is no linear memory, start function, host import, or WASI dependency. Any compatible host can instantiate the module and call an export. [WebAssembly numerical operations](https://webassembly.github.io/spec/core/exec/numerics.html) · [WebAssembly binary modules](https://webassembly.github.io/spec/core/binary/modules.html) · [wasm-encoder](https://docs.rs/wasm-encoder/0.245.1/wasm_encoder/)

A sum argument or result uses one core `i64`. Bits 63–32 contain the unsigned constructor tag, starting at zero in declaration order. Bits 31–0 contain an integer's two's-complement bit pattern, 0 or 1 for a Boolean, or zero for a nullary constructor. Foreign calls trap for out-of-range tags and noncanonical Boolean or nullary payloads. JavaScript hosts pass and receive these `i64` values as `BigInt`. For example, if `some` has tag 1, `#some(-1)` crosses the ABI as `0x00000001ffffffffn`. Reordering constructors changes external tags; hosts should pair a compiled module with the type declarations from the same revision. The interpreter's JSON boundary uses constructor IDs.

The ordinary verifier can execute sum-valued cases. Success on sampled inputs carries empirical evidence. The optional Z3 backend returns `unverified` with reason `unsupported_sum_types` for a declared contract using sums in its signature, body or any clause. A change to a type declaration invalidates cached compiled functions conservatively.

The Rust tests instantiate compiled modules in Node's WebAssembly engine and compare return values and traps with the interpreter, including overflow, nested scopes, short-circuiting and contract calls. Shared elaboration means this comparison primarily exercises runtime lowering, encoding and execution. Independent expected values and static rejection tests exercise the front end.
