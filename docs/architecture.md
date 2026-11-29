# Architecture and persistent representation

## Layers

| Component | Responsibility |
| --- | --- |
| `src/model.rs` | Typed semantic records and diagnostic payloads |
| `src/store.rs` | Content verification, snapshots, draft persistence, writer serialization and publication |
| `src/protocol.rs` | Semantic operations, snapshot selection, structural checks, example tests and evidence policy |
| `src/lang/syntax.rs` | Parse and print the small expression language |
| `src/lang.rs` | Resolve bindings and stable-ID calls, check types and acyclicity, elaborate checked instructions |
| `src/lang/execute.rs`, `verify.rs`, `wasm.rs` | Interpret instructions, check finite obligations and lower to core Wasm |
| `src/main.rs` | CLI shortcuts, JSONL framing and binary output |

The compiler consumes a logical program snapshot. Persistence handles revision and draft IDs. An exported program can be moved to a different store and imported without rewriting calls. Drafts can hold unresolved calls, incomplete migrations or type errors that the committed graph excludes.

## Logical schema

A program has ordered maps named `modules`, `functions` and, when present, `types`. Each map key equals the enclosed record's `id`. IDs are globally unique across functions, modules, declared types, their constructors and the reserved primitive types `int` and `bool`. The author chooses an ASCII identifier once. A name is also an ASCII identifier and must be unique in its namespace. Functions and types share a module-scoped display-name namespace. Constructor names are scoped by type. Expressions use stable IDs after `@` for functions and `#` for constructors. Tests, contracts and implementations belong to the function and have separate fields. Clause locations are field names and indexes within a specific immutable revision.

```json
{
  "id": "f_17",
  "name": "square",
  "module": "main",
  "params": [{"name": "x", "ty": "int"}],
  "returns": "int",
  "body": "x * x",
  "contract": {"requires": [], "ensures": ["result == x * x"]},
  "tests": [{"name": "negative", "args": [-3], "expected": 9}]
}
```

A module record has `id` and `name`. Parameter order, test order and contract-clause order are significant. Primitive types are referenced by their fixed IDs even if the CLI rendering changes. A declared sum has a stable ID, display name, module and ordered list of cases. Each case has a stable ID, a display name and an optional primitive payload type. Function references resolve in the selected snapshot. Selecting another revision can change behavior transitively while leaving every caller's own record identical.

## Store layout

```text
program.ain/
  HEAD                         current revision digest and LF
  revisions/<sha256>.json      immutable manifest with parent and ID-to-content maps
  entities/<sha256>.json       immutable module, function or type record
  .gitignore                   local-state exclusions
  drafts/tx-…                  mutable base revision plus a full candidate snapshot
  write.lock                   advisory lock for cooperating writers
```

Canonical records are UTF-8 JSON, serialized with ordered maps, the schema's field order, two-space indent and one trailing LF. A record digest is lowercase SHA-256 of those bytes. Expressions in a published program have canonical spacing and parentheses. Reproducibility requires the same toolchain and format. The revision digest includes its parent, so identical histories give identical revisions. Distinct histories can converge on byte-identical Wasm even when their revision digests differ. A no-op commit reuses HEAD. There are no timestamps, random IDs or local paths in a revision or Wasm module. Draft IDs are random and stay outside history.

Snapshots with named types use format 3. It adds a `types` map from stable type ID to entity digest, a `constructors` map from case ID to owning type, and a `type_uses` index from function ID to its sorted named-type dependencies. Empty maps can be omitted. The constructor order lives in the type entity and determines the compiled tags for that revision. Per-type case edits appear under the `cases` field in a semantic diff. [Sum type example](sum-types.md)

Primitive-only snapshots continue to use format 2. These manifests have fields `format`, `parent`, `modules`, `functions` and `calls`. The last maps each function ID to a sorted array of its direct callee IDs. Format 1 manifests remain readable and derive their graph on demand. Direct function-call edges are derived by static checking the body **and** clauses. A scoped committed read loads the manifest and required records. Reverse reachability can be calculated using the manifest alone. This saves body I/O and bounds response size by the chosen context. The manifest itself grows with the number of entities and edges. Draft edits currently write a full candidate snapshot. Validation and commit reuse unchanged instructions and contract/test evidence within a JSONL session. Draft graph queries, standalone verification, building and structural checks still process the full candidate or committed program. [Cache validity and measurements](incremental.md)

## Protected revisions

A local administrator can enroll a verified existing HEAD in a preferred-tier publication rule. Enrollment establishes a new format 4 revision with the original program and the preceding HEAD as its parent. Drafts based on the earlier HEAD then conflict. Formats 1, 2 and 3 remain open and retain their historical encodings and digests. Format 4 uses the existing entity/call/type indexes and requires a `protection` entry with two SHA-256 digests. Older readers reject the new format.

- `protection/<trust_sha256>.json` contains the trusted tier mapping, its digest, protected interface names and modules, the verifier identifier, and SHA-256 digests of the running verifier and solver executables. The checks bind five stable function IDs and their original public interfaces. The role formulas live in the trusted verifier. The ordinary program schema contains no editable mapping or proof override.
- `protection/<receipt_sha256>.json` contains the normalized candidate program digest, trust and policy digests, verifier and solver identities, and the successful proof report. The revision manifest references the receipt digest. This binds the accepted revision to the evidence without a circular hash. Candidate and policy hashes use the corresponding Rust record's canonical pretty JSON bytes including a final LF.
- `protection/solver-path.json` supplies the local absolute executable path as a JSON string. The path can differ between installations provided it resolves to the enrolled solver bytes. Keep immutable trust and receipt objects along with the protected revision. Provision the local solver path on the machine that will publish.

Every ordinary protected commit, including a no-op, first checks the base receipt's integrity and its binding to the original program. Under the writer lock the gate then checks the enrolled executable hashes and reproves the exact normalized candidate. All five protected roots and their reachable implementations and contracts participate. A proof from another candidate, a fresh file import or a successful sampled test cannot supply that evidence. The store installs the required objects before advancing HEAD. A rejected attempt retains the draft.

The first enrollment assumes a trusted operator, correctly identified routes, trustworthy verifier and solver binaries, their runtime environment, and exclusive control over the store's metadata and publication service. Ordinary clients submit transactions. For fixed-rule enrollment, changing the rule, trust anchors or pinned verifier requires an administrator to establish a new trusted lineage and authorize its use. Existing protected history remains addressable. A caller with raw filesystem or deployment privileges can select or rewrite a different HEAD outside this protocol. A fresh open store initialized from a logical export has its own publication history.

### Governed preferred-cap transition

An operator can enroll a new 80/90 project with a designated approver and experimental lineage. Its format 4 trust record adds the immutable `authority` and its receipt adds `governance`. Stores enrolled with a fixed rule preserve their original record encoding. Older readers of protected revisions reject the extra fields in governed trust or receipts. The project program can edit neither record.

The portable logical state identifies the history inside the governed lineage. It hashes a sorted compact JSON object containing `format:1`, `domain:"ainpl-governed-tier-state-v1"`, the complete `authority`, the previous logical state in `parent`, current `rule` and `candidate` digests, and `approved_proposal`. At enrollment `parent` is null. An ordinary publication sets `approved_proposal` to null and links the previous state. A no-op keeps its state. Editing a candidate and subsequently restoring it advances the chain twice. Initial enrollment on the same accepted program with the same subjects, authority and designated lineage deliberately reproduces the logical base on another installation. Different native builds or solver bytes have their own local trusted enrollment, proof and physical revision IDs.

Only the 90-to-95 transition can change the enrolled rule within this lineage. Under the writer lock, the publisher checks the draft's physical base, normalizes and validates its candidate, and recomputes the proposal against the current logical base. It verifies the approver's signed decision, retains the enrolled interface bindings and executable pins, and proves all five roots against the new cap. It stores the proposal, signature and old physical/logical links in an immutable transition object alongside the new trust, proof receipt and program. One HEAD replacement publishes them together. Later ordinary publications retain the transition digest and prove the current rule. The proposal, decision and new logical state are portable across matching logical replicas. Each replica records its own physical parent. The signing-key holder and administrator establish the project identity and approver's authority outside the store. The application trusts the host's system OpenSSH executable and runtime as well as the enrolled verifier and solver. [Protocol and signed bytes](interface.md#approving-the-experimental-90-to-95-change)

## Commit protocol

1. Begin pins the current revision and returns a private draft handle. A restart of the local tool preserves completed draft edits.
2. Mutations take the local writer lock and atomically replace the draft. Readers choose a draft or resolve one committed revision once per request.
3. Commit holds the writer lock, checks the base against HEAD, and validates the candidate, including its normalized published form. Static errors, failed stored examples and observed contract violations block publication. A general contract with incomplete positive evidence can be committed with an explicit `unverified` status.
4. The writer installs immutable content and a revision manifest before replacing HEAD by same-directory rename. Readers see the old or new graph. A process interrupted before publication can leave unreachable immutable files. Existing committed revisions remain addressable.
5. If the final directory sync fails after HEAD replacement, `HEAD_DURABILITY_UNKNOWN` reports the published digest and `published:true`. Read HEAD to reconcile before retrying.
6. On a stale base the API returns `TX_CONFLICT`. The draft survives for inspection and explicit replay into a new transaction. Rollback discards the chosen draft.

Use a local filesystem supporting advisory file locks and atomic same-directory rename. Direct file writers bypass that coordination. Content hashes detect corruption when objects are read. They provide integrity within a given digest, and assume a trusted HEAD and working directory.

## Working with Git

Add the store's HEAD, manifests, entities and generated .gitignore to your Git repository. Clone or check out those files to reproduce the snapshot. The tool recreates local draft infrastructure when needed. To review a change, pass the old and new HEAD digests to `diff_revisions`, then request changed fields in each revision. For example, replacing a function body while preserving its contract yields `fields:["body"]`. An independent edit to an ensures clause records `contract` as changed. A comparison against a mutable draft uses its current expression strings and can include unnormalized whitespace. Retained objects permit browsing both versions from the same store.

Git merging divergent HEAD files is an explicit semantic decision. Start from one revision, inspect the other, replay the desired changes in a draft, then validate and commit. There is no automatic graph merge or garbage collector in this milestone. A plain logical export is also suitable for human review, distribution and the benchmark's file-editing arm.
