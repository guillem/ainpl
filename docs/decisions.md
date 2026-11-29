# Initial decisions

## 001 • Identity, content and Git

Agents need a persistent address for a function even when a patch changes its body, name or module. Use a creator-assigned logical ID for references and a SHA-256 digest for each immutable version of an entity. This borrows content naming from Unison and compare-and-swap publication from Git. A flat directory of independently overwritten JSON files would let readers observe half a commit. Publish a manifest through one atomic HEAD replacement. This adds indirection and accumulates historical objects. Measure that cost before adding a database. [Unison](https://www.unison-lang.org/docs/the-big-idea/) · [Git reference transactions](https://git-scm.com/docs/git-update-ref)

## 002 • Projection and expressions

Start with a structured graph across functions and modules. Within a function, keep one small parsed expression language shared by the compiler, contracts and projections. Calls contain logical IDs. Normalize parsed expressions at publication. MPS demonstrates direct structural manipulation and multiple projections. Expression-level persistent IDs would require a policy for matching and merging subtrees. Defer them until tasks justify the complexity. [MPS model structure](https://www.jetbrains.com/help/mps/mps-project-structure.html)

## 003 • Portable execution and evidence

Use Rust, signed comparisons and wrapping 32-bit arithmetic, with standalone core WebAssembly modules. Keep the interpreter as an independently executed oracle for the backend. Track runtime enforcement, test outcomes and the domain covered by a verifier explicitly. Restrict proof to a finite, exhaustively checked fragment in this milestone. Unbounded integer reasoning would be unsound for the chosen arithmetic. Evaluate a bit-vector SMT backend next. [WebAssembly specification](https://webassembly.github.io/spec/core/intro/overview.html) · [Dafny guide](https://dafny.org/dafny/OnlineTutorial/guide)

## 004 • Where to measure

The research hypothesis is that stable references and scoped semantic operations reduce agent context and repair work as unrelated code grows. A semantic tool might offer the same benefit on an established language. Use a language-by-interface factorial comparison and identical behavioral oracles. Scripted traces can measure interface payload and correctness, while claims about model tokens, reliability or cost require actual controlled agent runs.
