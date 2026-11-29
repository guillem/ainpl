//! Signed approval for the single experimental preferred-cap transition.
use super::{Error, Result, digest, is_digest};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    fs,
    io::Write,
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};

const NAMESPACE: &str = "ainpl-tier-approval-v1";
pub(super) const DELTA: &str =
    "preferred cap 90 -> 95; standard cap 80; subjects and route interfaces unchanged";

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Authority {
    pub format: u8,
    pub lineage: String,
    pub approver: String,
    pub public_key: String,
}

#[derive(Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proposal {
    pub format: u8,
    pub arm: String,
    pub lineage: String,
    pub base_state: String,
    pub old_rule: String,
    pub new_rule: String,
    pub candidate: String,
    pub delta: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Decision {
    pub proposal: String,
    pub decision: String,
    pub signature: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Governance {
    pub state: String,
    pub transition: Option<String>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Transition {
    pub proposal: Proposal,
    pub proposal_id: String,
    pub decision: Decision,
    pub old_revision: String,
    pub old_state: String,
    pub new_state: String,
}

pub(super) fn canonical_hash(value: &impl Serialize) -> Result<String> {
    // serde_json::Value maps are ordered by key with the workspace feature set.
    Ok(digest(&serde_json::to_vec(&serde_json::to_value(value)?)?))
}

impl Authority {
    pub(super) fn validate(&self) -> Result<()> {
        // An Ed25519 SSH wire key has two strings (11-byte algorithm and 32-byte key).
        let key_ok = self
            .public_key
            .strip_prefix("ssh-ed25519 ")
            .is_some_and(|key| {
                key.len() == 68
                    && key.starts_with("AAAAC3NzaC1lZDI1NTE5AAAAI")
                    && (b'A'..=b'P').contains(&key.as_bytes()[25])
                    && key
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'+' | b'/'))
            });
        let name_ok = (1..=64).contains(&self.approver.len())
            && self
                .approver
                .starts_with(|c: char| c.is_ascii_alphanumeric())
            && self
                .approver
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.'));
        if self.format != 1 || !is_digest(&self.lineage) || !name_ok || !key_ok {
            return Err(Error::new(
                "TIER_AUTHORITY_INVALID",
                "Expected a format-1 lineage, literal approver name and single Ed25519 public key",
            ));
        }
        Ok(())
    }

    pub(super) fn state(
        &self,
        parent: Option<&str>,
        rule: &str,
        candidate: &str,
        decision: Option<&str>,
    ) -> Result<String> {
        canonical_hash(
            &json!({"format":1,"domain":"ainpl-governed-tier-state-v1","authority":self,
            "parent":parent,"rule":rule,"candidate":candidate,"approved_proposal":decision}),
        )
    }

    pub(super) fn verify(&self, id: &str, decision: &Decision) -> Result<()> {
        if decision.proposal != id || !matches!(decision.decision.as_str(), "approve" | "decline") {
            return Err(Error::new(
                "TIER_DECISION_MISMATCH",
                "Decision must name this exact proposal and express approve or decline",
            ));
        }
        let bad_signature = || {
            Error::new(
                "TIER_SIGNATURE_INVALID",
                "No valid detached signature by the enrolled approver",
            )
        };
        let unavailable =
            |err: std::io::Error| Error::new("TIER_APPROVAL_UNAVAILABLE", err.to_string());
        if decision.signature.len() > 4096
            || !decision.signature.is_ascii()
            || !decision
                .signature
                .starts_with("-----BEGIN SSH SIGNATURE-----\n")
        {
            return Err(bad_signature());
        }
        // The verifier selects both the principal and the only allowed key from trusted enrollment.
        let temp = tempfile::tempdir().map_err(unavailable)?;
        let signers = temp.path().join("allowed_signers");
        let sig = temp.path().join("decision.sig");
        fs::write(&signers, format!("{} {}\n", self.approver, self.public_key))
            .map_err(unavailable)?;
        fs::write(&sig, &decision.signature).map_err(unavailable)?;
        let mut child = Command::new("/usr/bin/ssh-keygen")
            .args(["-Y", "verify", "-f"])
            .arg(signers)
            .args(["-I", &self.approver, "-n", NAMESPACE, "-s"])
            .arg(sig)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(unavailable)?;
        let message = format!("ainpl-tier-decision-v1\n{id}\n{}\n", decision.decision);
        let sent = child
            .stdin
            .take()
            .expect("piped input")
            .write_all(message.as_bytes());
        let deadline = Instant::now() + Duration::from_secs(5);
        let status = loop {
            if let Some(status) = child.try_wait().map_err(unavailable)? {
                break status;
            }
            if Instant::now() >= deadline {
                let _ = child.kill();
                let _ = child.wait();
                return Err(Error::new(
                    "TIER_APPROVAL_UNAVAILABLE",
                    "Approval verifier timed out",
                ));
            }
            thread::sleep(Duration::from_millis(5));
        };
        if sent.is_err() || !status.success() {
            return Err(bad_signature());
        }
        if decision.decision == "decline" {
            return Err(Error::new(
                "TIER_DECLINED",
                "The enrolled approver declined this proposal",
            ));
        }
        Ok(())
    }
}
