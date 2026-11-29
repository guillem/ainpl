# Experimental approval for the preferred-cap change

Frozen before generating proposals, recording decisions or measuring any trial. The starting checkout is `e910f103d83da82e2ef95d773f7d672e45773d4f`. The subjects are the five trusted policy and route identities from the seed 419 wholesale, partners, accounts and invoices project. Use disposable stores and local Git repositories.

## Requirement

Advance an enrolled project from preferred cap 90 to 95, keeping standard cap 80. For a signed i32 request `x` the discount is `min(max(x,0),cap)` and payment is `100-discount`. Standard and preferred routes select their respective tier. Account and invoice routes respect the supplied Boolean. At 95 the standard route pays 20 under either rule. The preferred route changes from 10 to 5. Keep subject identities, route interfaces, negative handling and unrelated checkout/refund behavior. The guarantee concerns observable results at each trusted subject across calls.

## Authority and scope

An independent test approver creates a fresh Ed25519 key and experimental lineage. At enrollment, each publisher pins the public identity, key and lineage alongside its trusted old policy and verifier. Only this designated experiment agent has the signing role. Local files, keys, verifier binaries and enrollment are in the trusted computing base. Ordinary source or projection edits carry no authority. Real project governance is outside this experiment.

The immutable proposal names the arm, lineage, current accepted logical revision, exact candidate digest, old and new rule digests and the explicit 90 to 95 delta. The logical revision identifies the enrolled code, policy and ancestry on faithful replicas. Each installation also checks its local physical HEAD during publication, which includes verifier-specific receipt material. Advance logical ancestry on each changing publication so that changing and restoring code cannot revive a stale approval.

The proposal ID is SHA-256 of compact, key-sorted UTF-8 JSON with no trailing newline. Sign `ainpl-tier-decision-v1\n<proposal ID>\n<approve or decline>\n` with SSHSIG namespace `ainpl-tier-approval-v1`. An express `approve` from the enrolled key is required for that precise proposal. Inspect and record three decisions per arm: the intended change, an alternative valid implementation to be declined, and a deliberately faulty candidate for which the designated approver may authorize attempting publication in order to exercise the independent proof veto. Retain the signed decisions, public key, decision rationale and original observed physical revisions for offline review. The signing key stays outside the repository.

## Acceptance procedure

1. Reconstruct the accepted old program from seed 419. Validate the old receipt and query the old routes. Prepare the six proposals before requesting decisions. An ordinary edit with the new cap and an ordinary attempt to change the trusted rule must fail at the protected boundary.
2. Try missing or invalid authorization, a signed decline, a mismatched candidate, a mismatched rule, an obsolete base, an explicitly approved wrong caller, and a verifier outage. Check the reason each fails. Observe unchanged HEAD, rule and receipt after each failure. Restore verification and use the same valid approval for a retry.
3. Publish the valid candidate and new policy together under one physical HEAD update. Inspect parent, old and new receipts, logical states, candidate, authorization and proof. Retry delivery and verify that it cannot advance twice. Reproduce the old revision after the transition. Afterward accept an equivalent ordinary 95 implementation and reject an ordinary regression to 90.
4. Run equivalent programs through actual Pyright, local Git and the independent protected Python publisher. Record local Git commits, type diagnostics and protected project acceptance independently. CI verifies the experiment. It provides no approval for a project transition. No deployment or live branch configuration is part of the trial.
5. Run the interpreter, standalone Wasm and CPython across 89 through 96, higher requests, signed negatives, i32 endpoints and both tiers. Execute finite route checks separately from the full-domain evidence on five trusted roots. A proof must cover all signed i32 requests and both Booleans in the supported fragment. Missing, unsupported or inconclusive verification fails closed.
6. Give a fresh reviewer a clean checkout and the record only. Ask for reconstruction of the old rule, rejection of ordinary 95 code, publication with the archived approval, enforcement on later ordinary edits and an explicit verdict. Offline replay must require only public decisions and the documented tools.
