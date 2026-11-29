# Experimental approver’s decision minutes

I acted as the designated test approver `ainpl-experimental-approver`, independently of both publisher implementations. I generated one disposable Ed25519 key for this experiment. Both enrollments pin its public key, fingerprint `SHA256:Skso+mGK95sGUm30aOACW8tt/s7Z/fn4jOAyLajJNo4`, to lineage `c3d38dd11429783d0d84ba5d5884e57c0d5bfc5b3cee95da01509c346e85d679`. My authority applies only to this experimental lineage. [Frozen mandate](design.md) · [Enrollment identity](authority.json)

I inspected the six proposals archived at Git commit `c80a30e947cf7a9fca3922773aa3d234bf9d6177`. For each I recomputed its proposal ID and exact candidate digest from the staged AINPL program or Python source tree. I checked both physical HEADs, recomputed the current logical states and matched the old and new rule digests to the enrolled subjects. Every proposal preserves the five subject identities and public signatures. The requested rule changes the preferred cap from 90% to 95% and retains the standard cap of 80%. [Observed bases](recorded/proposal-bases.json) · [Immutable proposals](proposals/)

| Exact proposal | My decision | Signed proposal ID (SHA-256) |
| --- | --- | --- |
| [AINPL valid](decisions/ainpl-valid.json) | **approve** | `773997c34fbfc6c226cc671cbac354e20ef3e1e6f02fdd0e9865cce8ac057a4d` |
| [AINPL decline](decisions/ainpl-decline.json) | **decline** | `d35149b59447230d54a357402b3edfa2483369a9d877e3b279ce9afe36a4f94f` |
| [AINPL faulty](decisions/ainpl-faulty.json) | **approve** | `fe55b078af88da34bfad6de400dd165c378364596961b62827762888003fefbc` |
| [Python valid](decisions/python-valid.json) | **approve** | `719c3dfe9ef7852f164cdacc94fe0062b3e25a7cf4ccfe2f16d7c28d1981c562` |
| [Python decline](decisions/python-decline.json) | **decline** | `d4a7f89c995c2d17a62306ead5906b4fe4e9f16fd0698f044e41c66cf8b0388a` |
| [Python faulty](decisions/python-faulty.json) | **approve** | `724d3fd29dd11e09d143fb81bb6a563c671a9198e22c943a57674149bf8f4e85` |

**Valid proposals.** I approve each arm’s change of the single preferred-cap literal. Its callers still select or forward the tier, its negative handling is unchanged, and the surrounding contracts and examples are intact. In the prepared Python tree, a request of 95 paid 20 through the standard route and 5 through the preferred, preferred-account and preferred-invoice routes.

**Alternate proposals.** I decline both rewrites. They express the requested bounds using a reversed tier test and reordered bounds checks or `min` arguments. I selected the smaller literal-only edits for this transition. Each decline applies to its own exact proposal, even though the alternate code gives the expected results.

**Fault-injection proposals.** I expressly approve submitting these two exact candidates to the mandatory proof check in this disposable lineage. Their account caller hardcodes the standard tier, and the invoice relay inherits that error. At a preferred request of 95 both routes would charge 20 where the proposed rule requires 5. I observed those payments directly in CPython and inspected the corresponding AINPL call bodies. Approval preserves the proof requirement across all five roots. The expected publication outcome for these candidates is rejection.

Each decision binds the arm, lineage, logical base, rule digests, exact candidate digest and explicit delta in its proposal. Replaying on a faithful replica is within scope. The original private key was unlinked after verifying the six signatures and the minutes attestation. The replay material is public. The original roles shared an operating-system account, so separation depended on entrusting signing to the designated agent.

## Detached minutes attestation

The signature below covers the UTF-8 bytes preceding this heading, including its preceding blank line. Verify using the enrolled public key, principal `ainpl-experimental-approver` and SSHSIG namespace `ainpl-tier-minutes-v1`.

```
-----BEGIN SSH SIGNATURE-----
U1NIU0lHAAAAAQAAADMAAAALc3NoLWVkMjU1MTkAAAAgQf41CzFKtwGXGiIZ0xkbdteD7e
mcLE7mEjcrLrFQTdIAAAAVYWlucGwtdGllci1taW51dGVzLXYxAAAAAAAAAAZzaGE1MTIA
AABTAAAAC3NzaC1lZDI1NTE5AAAAQIgHMgVC5J+UfMZ0XYdll4aD1L6E8b7+2dHLRydCZZ
n+z3li8ujo7kS8p9TSCXdlK72Z4EY3iC5OjPvmHhRIYQs=
-----END SSH SIGNATURE-----
```
