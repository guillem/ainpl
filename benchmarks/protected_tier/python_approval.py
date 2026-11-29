"""Trust anchor and detached decision for the disposable preferred-tier transition."""
import base64
import binascii
import os
from pathlib import Path
import re
import subprocess
import tempfile

from python_proof import Rejected

DELTA = "preferred cap 90 -> 95; standard cap 80; subjects and route interfaces unchanged"
NAMESPACE = "ainpl-tier-approval-v1"
SSH_KEYGEN = "/usr/bin/ssh-keygen"


def authority_check(authority):
    keys = {"format", "lineage", "approver", "public_key"}
    if (not isinstance(authority, dict) or set(authority) != keys or
            type(authority["format"]) is not int or authority["format"] != 1):
        raise Rejected("AUTHORITY_INVALID", "Expected version 1 lineage, approver and public key")
    if not isinstance(authority["lineage"], str) or not re.fullmatch("[0-9a-f]{64}", authority["lineage"]):
        raise Rejected("AUTHORITY_INVALID", "Lineage must be a lowercase SHA-256 identifier")
    principal = authority["approver"]
    if not isinstance(principal, str) or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", principal):
        raise Rejected("AUTHORITY_INVALID", "Invalid approver identifier")
    key = authority["public_key"]
    if not isinstance(key, str) or not re.fullmatch("ssh-ed25519 [A-Za-z0-9+/]{68}", key):
        raise Rejected("AUTHORITY_INVALID", "Expected one plain Ed25519 public key")
    # OpenSSH wire strings containing exactly the algorithm and 32-byte key.
    blob = base64.b64decode(key.split(" ")[1], validate=True)
    if len(blob) != 51 or not blob.startswith(b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20"):
        raise Rejected("AUTHORITY_INVALID", "Malformed Ed25519 public key")
    return authority


def require_decision(authority, proposal_hash, decision):
    if not isinstance(decision, dict) or set(decision) != {"proposal", "decision", "signature"}:
        raise Rejected("APPROVAL_INVALID", "Expected an express signed approval or decline")
    if decision["proposal"] != proposal_hash:
        raise Rejected("APPROVAL_MISMATCH", "Decision identifies a different proposal", expected=proposal_hash)
    vote, signature = decision["decision"], decision["signature"]
    if vote not in ("approve", "decline") or not isinstance(signature, str) or len(signature) > 16384:
        raise Rejected("APPROVAL_INVALID", "Unsupported decision or detached signature")
    # Verify exactly one armor block; preserve the approver's original bytes in the receipt.
    if not re.fullmatch(r"-----BEGIN SSH SIGNATURE-----\n(?:[A-Za-z0-9+/=]+\n)+-----END SSH SIGNATURE-----\n?", signature):
        raise Rejected("APPROVAL_INVALID", "Malformed SSHSIG armor")
    try:
        base64.b64decode("".join(signature.splitlines()[1:-1]), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise Rejected("APPROVAL_INVALID", "Malformed SSHSIG payload") from exc
    with tempfile.TemporaryDirectory() as temp:
        signers = Path(temp) / "allowed_signers"
        sigfile = Path(temp) / "decision.sig"
        signers.write_text(f"{authority['approver']} {authority['public_key']}\n", encoding="ascii")
        sigfile.write_text(signature, encoding="ascii")
        message = f"ainpl-tier-decision-v1\n{proposal_hash}\n{vote}\n".encode("ascii")
        try:
            verify = subprocess.run(
                [SSH_KEYGEN, "-Y", "verify", "-f", str(signers), "-I", authority["approver"],
                 "-n", NAMESPACE, "-s", str(sigfile)], input=message,
                capture_output=True, timeout=5, env={"PATH": os.defpath, "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError) as exc:
            raise Rejected("EVIDENCE_UNAVAILABLE", "Decision verifier unavailable") from exc
    if verify.returncode != 0:
        raise Rejected("APPROVAL_INVALID", "Signature verification against enrolled approver failed",
                       proposal=proposal_hash)
    if vote != "approve":
        raise Rejected("APPROVAL_DECLINED", "Enrolled approver declined this proposal", proposal=proposal_hash)
