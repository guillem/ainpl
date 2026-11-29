# Language and execution model

A module contains functions with declared parameter and result types. An implementation is a single expression. Functions call each other by stable ID. Display names can change independently. The two primitive type IDs are `int` (signed 32-bit integer) and `bool`. In JSON, pass an integer or a literal Boolean. A function has one result.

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
           | "let" binding "=" expr "in" expr
           | "if" expr "then" expr "else" expr ;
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

Bindings are immutable. Every expression has one inferred type checked against its use. Functions declare their boundary types explicitly. The only external inputs to a function are its arguments. There are no imports, mutable state, implicit coercions, recursion, division, floating point, or AI runtime in version 1. The static call graph includes calls in every body and clause, even calls beneath a conditional. A cycle anywhere in this graph is a validation error.

## Contracts and evidence

`requires` and `ensures` each contain an ordered list of Boolean expressions. At every call, evaluate preconditions in order. A false clause traps. When entry succeeds, evaluate the body once, bind its value to `result`, and evaluate postconditions in order. The interpreter names the clause that failed. WebAssembly traps at the same check. A call inside a contract invokes its own entry and exit checks.

The verification claim covers a function invocation. For each well-typed input, evaluating its entry clauses must either cleanly reject it at its own false precondition or admit it. An admitted invocation must finish with all checks satisfied, including checks in callees. A callee's failure while evaluating an entry clause also witnesses failure of this obligation.

| Evidence | Interpretation |
| --- | --- |
| Static validation | Establishes expression types, call resolution, arities, acyclicity and purity within this language. |
| `proven` | For a call-free function with at most eight Boolean parameters, the verifier enumerated **every** input under the checked interpreter semantics. This includes the one empty tuple for a nullary function. The finite conjunction establishes the claim by exhaustion. `vacuous: true` means all inputs were rejected at entry. |
| `disproven` | The attached argument tuple reproduces a failed obligation. The diagnostic names the failed function and clause. |
| `unverified` | A general function may be checked on stored test inputs and deterministic boundary samples. Successful samples provide empirical evidence only. A resource limit also leaves the claim open and appears under `incomplete`. |
| `no_contract` | The function declares no clauses. Its callees may still enforce their own contracts. |

For completed verification runs, `inputs_examined` counts attempted inputs and `inputs_admitted` counts inputs that passed the entry requirements. On early failure, `inputs_completed` counts successful invocations before the witness or resource limit. Testing an expected value is a separate check on a specific example. A successful static check, a passed example, a runtime guard and an exhausted finite domain each convey different evidence. Finite-domain proofs trust the parser, type checker and interpreter. Version 1 has no independently checked proof certificate.

## Compilation, execution and interoperability

The lexer and precedence parser produce expression trees. Elaboration resolves identifiers to slots and calls to function indices, checks types, gathers dependency edges and lowers branches to a structured stack instruction sequence. A graph pass rejects call cycles. The interpreter executes checked instructions with explicit frames and an operand stack. Its per-invocation budget is one million instructions across all frames. An exhausted budget returns `E_FUEL`. WebAssembly execution follows the host engine's resource limits.

The backend emits a core Wasm binary through the `wasm-encoder` crate. Modules export one function per stable ID, ordered by ID. Each argument and return value uses the core `i32` ABI. A Boolean value crosses the ABI as 0 or 1, and any other Boolean argument traps at entry. The module uses structured control flow, integer operations, function calls, and locals. There is no linear memory, start function, host import, or WASI dependency. Any compatible host can instantiate the module and call an export. [WebAssembly numerical operations](https://webassembly.github.io/spec/core/exec/numerics.html) · [WebAssembly binary modules](https://webassembly.github.io/spec/core/binary/modules.html) · [wasm-encoder](https://docs.rs/wasm-encoder/0.245.1/wasm_encoder/)

The Rust tests instantiate compiled modules in Node's WebAssembly engine and compare return values and traps with the interpreter, including overflow, nested scopes, short-circuiting and contract calls. Shared elaboration means this comparison primarily exercises runtime lowering, encoding and execution. Independent expected values and static rejection tests exercise the front end.
