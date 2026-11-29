# Initial decisions

## 001 • Identity, content and Git

Agents need a persistent address for a function even when a patch changes its body, name or module. Use a creator-assigned logical ID for references and a SHA-256 digest for each immutable version of an entity. This borrows content naming from Unison and compare-and-swap publication from Git. A flat directory of independently overwritten JSON files would let readers observe half a commit. Publish a manifest through one atomic HEAD replacement. This adds indirection and accumulates historical objects. Measure that cost before adding a database. [Unison](https://www.unison-lang.org/docs/the-big-idea/) · [Git reference transactions](https://git-scm.com/docs/git-update-ref)

## 002 • Projection and expressions

Start with a structured graph across functions and modules. Within a function, keep one small parsed expression language shared by the compiler, contracts and projections. Calls contain logical IDs. Normalize parsed expressions at publication. MPS demonstrates direct structural manipulation and multiple projections. Expression-level persistent IDs would require a policy for matching and merging subtrees. Defer them until tasks justify the complexity. [MPS model structure](https://www.jetbrains.com/help/mps/mps-project-structure.html)

## 003 • Portable execution and evidence

Use Rust, signed comparisons and wrapping 32-bit arithmetic, with standalone core WebAssembly modules. Keep the interpreter as an independently executed oracle for the backend. Track runtime enforcement, test outcomes and the domain covered by a verifier explicitly. Restrict proof to a finite, exhaustively checked fragment in this milestone. Unbounded integer reasoning would be unsound for the chosen arithmetic. Evaluate a bit-vector SMT backend next. [WebAssembly specification](https://webassembly.github.io/spec/core/intro/overview.html) · [Dafny guide](https://dafny.org/dafny/OnlineTutorial/guide)

## 004 • Where to measure

The research hypothesis is that stable references and scoped semantic operations reduce agent context and repair work as unrelated code grows. A semantic tool might offer the same benefit on an established language. Use a language-by-interface factorial comparison and identical behavioral oracles. Scripted traces can measure interface payload and correctness, while claims about model tokens, reliability or cost require actual controlled agent runs.

## 005 • Scoped signature edits

In the original four-arm calibration, the native editing protocol could replace a body or rename an entity. Changing its signature required a full export and import. Adding 128 irrelevant functions increased the scripted exchange from 628 to 17,268 tokens with the cl100k_base vocabulary. Introduce one operation that changes parameters and return type by logical ID. Permit broken callers in the draft and repair them before publishing. The same task took one more call and stayed at 451 wire tokens across all three fixture sizes. Keep the original path as a benchmark condition. The larger operation menu adds overhead even to tasks that never use it. [Benchmark protocol and observations](benchmark.md)

## 006 • Flat named sums

An integer sentinel makes an absent value easy to confuse with a legitimate zero. Give each declared type and case its own logical ID, require exhaustive matches, and use one tagged 64-bit value for the Wasm boundary. A declaration can express a concrete Option or Result without adding type parameters, heap allocation, or a new host dependency. The case ID survives a rename or move. Its numerical Wasm tag depends on declaration order, so an external host must use the declarations for its compiled revision. Changing a type declaration currently invalidates the session cache. [Language semantics and ABI](language.md) · [Working example](sum-types.md)

## 007 • Lexical discovery alongside exact lookup

The local 3B model supplied business-language phrases to an operation that searched for a literal substring. Preserve that operation for known names and reproducible prior experiments. Add a separate lookup that splits identifiers and weighs matches to entity and enclosing names. A returned stable ID can be inspected or followed through its call graph. On 15 calibration graphs the wholesale phrase ranked the public entry first every time, but its underlying policy was absent from the first three hits. The measurements distinguish reaching an entry from identifying a dependency or completing the edit. [Retrieval experiment](retrieval.md)

## 008 • Opt-in proof at publication

The preferred-tier migration produced a type-correct account caller that charged a preferred customer 20% at a request of 95%. Z3 could still prove the shared policy by itself. For an enrolled store, bind five observable behavior obligations to immutable function identities and signatures outside the editable program. Prove all five against the normalized candidate and their transitive dependencies, including reachable contract failures, on every ordinary commit. Store the immutable trust and proof receipt in the protected revision. Open projects keep their existing validation and revision formats. The additional solver dependency, conservative fragment and build-specific trust pin are costs chosen at enrollment. [Protected revisions](architecture.md) · [Matched control results](protected-tier-review.md)

## 009 • Explicit approval for a bounded rule change

A program can satisfy a proposed rule before anyone has authorized using it. An enrolled experimental lineage can therefore accept one exact change to its preferred-tier cap when the designated approver signs the proposal and the normalized candidate proves the new rule across all five roots. The logical base binds prior governed history across installations. The physical base binds the local transaction to the exact current revision and its verifier pins. This lets a fresh checkout replay a signed decision without distributing a signing credential. [Format and trust assumptions](architecture.md#governed-preferred-cap-transition) · [Approval protocol](interface.md#approving-the-experimental-90-to-95-change)
