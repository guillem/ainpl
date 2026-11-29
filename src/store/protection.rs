//! An opted-in store inherits its immutable publication rule from its current revision.
//! Policy, local solver selection and proof receipts are outside the editable Program.
use super::governance::{DELTA, Governance, Transition, canonical_hash};
use super::{
    Authority, Calls, Decision, Draft, Error, Proposal, Result, Store, digest, encode, replace,
};
use crate::lang::protected::{self, TierPolicy, VERIFIER_ID};
use crate::model::Program;
use crate::protocol::{call_index, checked, type_index};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};

const DIR: &str = "protection";
const SOLVER_PATH: &str = "protection/solver-path.json";

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Protection {
    pub(super) trust_sha256: String,
    pub(super) receipt_sha256: String,
}

#[derive(Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
struct Binding {
    module_id: String,
    module_name: String,
    function_name: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Trust {
    policy: TierPolicy,
    policy_sha256: String,
    bindings: BTreeMap<String, Binding>,
    verifier: String,
    verifier_sha256: String,
    solver_sha256: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    authority: Option<Authority>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Receipt {
    candidate_sha256: String,
    policy_sha256: String,
    trust_sha256: String,
    verifier: String,
    verifier_sha256: String,
    solver_sha256: String,
    evidence: Value,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    governance: Option<Governance>,
}

fn unavailable(message: impl Into<String>) -> Error {
    Error::new("PROTECTED_EVIDENCE_UNAVAILABLE", message)
}

fn artifact_hash(path: &Path) -> Result<String> {
    let mut hash = Sha256::new();
    let mut file =
        File::open(path).map_err(|err| unavailable(format!("Open trusted executable: {err}")))?;
    io::copy(&mut file, &mut hash)
        .map_err(|err| unavailable(format!("Hash trusted executable: {err}")))?;
    Ok(format!("{:x}", hash.finalize()))
}

fn verifier_hash() -> Result<String> {
    let executable = std::env::current_exe().map_err(|err| unavailable(err.to_string()))?;
    artifact_hash(&executable)
}

fn bindings(
    program: &Program,
    policy: &TierPolicy,
) -> std::result::Result<BTreeMap<String, Binding>, Value> {
    let mut entries = BTreeMap::new();
    for id in [
        &policy.policy,
        &policy.standard,
        &policy.preferred,
        &policy.dynamic,
        &policy.relay,
    ] {
        let Some(f) = program.functions.get(id) else {
            return Err(
                json!({"status":"unverified","reason":"missing_protected_function","entity":id}),
            );
        };
        let Some(module) = program.modules.get(&f.module) else {
            return Err(
                json!({"status":"unverified","reason":"missing_protected_module","entity":id}),
            );
        };
        entries.insert(
            id.clone(),
            Binding {
                module_id: module.id.clone(),
                module_name: module.name.clone(),
                function_name: f.name.clone(),
            },
        );
    }
    Ok(entries)
}

impl Trust {
    fn prove(&self, program: &Program, trust_id: &str, solver: &Path) -> Result<Receipt> {
        let candidate = digest(&encode(program)?);
        let denied = |evidence: Value| {
            Error::new("PROTECTED_RULE_FAILED", "The candidate has no complete proof of its protected tier rule")
                .details(json!({"candidate_sha256":candidate,"policy_sha256":self.policy_sha256,
                    "trust_sha256":trust_id,"verifier":self.verifier,"verifier_sha256":self.verifier_sha256,
                    "solver_sha256":self.solver_sha256,"evidence":evidence}))
        };
        let identity_error = |err: Error| {
            err.details(json!({"candidate_sha256":candidate,
            "policy_sha256":self.policy_sha256,"trust_sha256":trust_id,"verifier":self.verifier,
            "verifier_sha256":self.verifier_sha256,"solver_sha256":self.solver_sha256}))
        };
        if self.verifier != VERIFIER_ID
            || verifier_hash().map_err(identity_error)? != self.verifier_sha256
        {
            return Err(identity_error(unavailable(
                "The running verifier differs from the enrolled executable",
            )));
        }
        if !solver.is_absolute()
            || artifact_hash(solver).map_err(identity_error)? != self.solver_sha256
        {
            return Err(identity_error(unavailable(
                "The solver differs from the enrolled executable",
            )));
        }
        let actual = bindings(program, &self.policy).map_err(denied)?;
        if actual != self.bindings {
            return Err(denied(
                json!({"status":"unverified","reason":"protected_interface_changed","expected":self.bindings,"actual":actual}),
            ));
        }
        let evidence = protected::verify(program, &self.policy, solver).map_err(denied)?;
        if evidence["status"] != "proven" {
            return Err(denied(evidence));
        }
        Ok(Receipt {
            candidate_sha256: candidate,
            policy_sha256: self.policy_sha256.clone(),
            trust_sha256: trust_id.to_owned(),
            verifier: self.verifier.clone(),
            verifier_sha256: self.verifier_sha256.clone(),
            solver_sha256: self.solver_sha256.clone(),
            evidence,
            governance: None,
        })
    }
}

impl Store {
    /// Local administrative enrollment for a project with a fixed rule.
    pub fn protect_tier(&self, policy: TierPolicy, solver: &Path) -> Result<Value> {
        self.enroll_tier(policy, solver, None)
    }

    pub fn enroll_tier(
        &self,
        policy: TierPolicy,
        solver: &Path,
        authority: Option<Authority>,
    ) -> Result<Value> {
        let _lock = self.lock()?;
        let base = self.head()?;
        let manifest = self.manifest(&base)?;
        if manifest.protection.is_some() {
            return Err(Error::new(
                "ALREADY_PROTECTED",
                "This store already has a trusted publication rule",
            ));
        }
        if policy.format != 1 || policy.preferred_cap.is_some() {
            return Err(Error::new(
                "TIER_ENROLLMENT_INVALID",
                "Only the original 80/90 rule can be enrolled",
            ));
        }
        if let Some(authority) = &authority {
            authority.validate()?;
        }
        if !solver.is_absolute() {
            return Err(unavailable(
                "Enrollment requires an absolute path to the trusted solver",
            ));
        }
        let solver = fs::canonicalize(solver).map_err(|err| unavailable(err.to_string()))?;
        let program = self.load_records(&manifest)?;
        let names = bindings(&program, &policy).map_err(|why| {
            Error::new(
                "PROTECTED_RULE_FAILED",
                "The enrolled policy must cover existing identities",
            )
            .details(why)
        })?;
        let trust = Trust {
            policy_sha256: digest(&encode(&policy)?),
            policy,
            bindings: names,
            verifier: VERIFIER_ID.to_owned(),
            verifier_sha256: verifier_hash()?,
            solver_sha256: artifact_hash(&solver)?,
            authority,
        };
        let trust_id = digest(&encode(&trust)?);
        let mut receipt = trust.prove(&program, &trust_id, &solver)?;
        if let Some(authority) = &trust.authority {
            receipt.governance = Some(Governance {
                state: authority.state(
                    None,
                    &trust.policy_sha256,
                    &receipt.candidate_sha256,
                    None,
                )?,
                transition: None,
            });
        }
        let validated = checked(&program).map_err(|diagnostics| {
            Error::new("VALIDATION_FAILED", "The enrollment base is invalid")
                .details(json!({"diagnostics":diagnostics}))
        })?;
        fs::create_dir_all(self.path(DIR))?;
        // Install every prerequisite before making the new protected revision visible.
        let protection = Protection {
            trust_sha256: self.put(DIR, &trust)?,
            receipt_sha256: self.put(DIR, &receipt)?,
        };
        replace(&self.path(SOLVER_PATH), &encode(&solver)?)?;
        let revision = self.publish(
            Some(&base),
            &program,
            call_index(&program, &validated),
            type_index(&program, &validated),
            Some(protection),
        )?;
        self.protection_report(&revision)
    }

    fn protection_records(&self, anchor: &Protection, base: &Program) -> Result<(Trust, Receipt)> {
        let fetch_error = |err: Error| {
            unavailable("Missing or corrupt protected publication metadata")
                .details(json!({"cause":err}))
        };
        let trust: Trust = self.get(DIR, &anchor.trust_sha256).map_err(fetch_error)?;
        let receipt: Receipt = self.get(DIR, &anchor.receipt_sha256).map_err(fetch_error)?;
        if receipt.trust_sha256 != anchor.trust_sha256
            || receipt.policy_sha256 != trust.policy_sha256
            || trust.policy_sha256 != digest(&encode(&trust.policy)?)
            || receipt.candidate_sha256 != digest(&encode(base)?)
            || receipt.verifier != trust.verifier
            || receipt.verifier_sha256 != trust.verifier_sha256
            || receipt.solver_sha256 != trust.solver_sha256
            || receipt.evidence["status"] != "proven"
            || trust.authority.is_some() != receipt.governance.is_some()
        {
            return Err(unavailable(
                "The revision's receipt does not bind its exact program, trust and verifier",
            ));
        }
        if let Some(g) = &receipt.governance {
            if !super::is_digest(&g.state) || (trust.policy.format == 2) != g.transition.is_some() {
                return Err(unavailable(
                    "The governed state has an inconsistent approval history",
                ));
            }
            if let Some(id) = &g.transition {
                let transition: Transition = self.get(DIR, id).map_err(fetch_error)?;
                if transition.proposal.new_rule != trust.policy_sha256
                    || transition.proposal_id != canonical_hash(&transition.proposal)?
                    || transition.decision.proposal != transition.proposal_id
                    || transition.decision.decision != "approve"
                {
                    return Err(unavailable("The archived decision does not bind this rule"));
                }
            }
        }
        Ok((trust, receipt))
    }

    pub(super) fn recheck_protection(
        &self,
        anchor: &Protection,
        base: &Program,
        candidate: &Program,
    ) -> Result<Protection> {
        let (trust, prior) = self.protection_records(anchor, base)?;
        let mut receipt = trust.prove(candidate, &anchor.trust_sha256, &self.local_solver()?)?;
        if let (Some(authority), Some(mut history)) = (&trust.authority, prior.governance) {
            if prior.candidate_sha256 != receipt.candidate_sha256 {
                history.state = authority.state(
                    Some(&history.state),
                    &trust.policy_sha256,
                    &receipt.candidate_sha256,
                    None,
                )?;
            }
            receipt.governance = Some(history);
        }
        Ok(Protection {
            trust_sha256: anchor.trust_sha256.clone(),
            receipt_sha256: self.put(DIR, &receipt)?,
        })
    }

    fn local_solver(&self) -> Result<PathBuf> {
        let local = fs::read(self.path(SOLVER_PATH))
            .map_err(|err| unavailable(format!("Read local solver path: {err}")))?;
        serde_json::from_slice(&local)
            .map_err(|err| unavailable(format!("Invalid local solver path: {err}")))
    }

    // Caller holds the writer lock and has validated and normalized the complete draft.
    fn prepare_transition(&self, draft: &Draft) -> Result<(Proposal, Trust)> {
        self.ensure_current(&draft.base)?;
        let manifest = self.manifest(&draft.base)?;
        let unauthorized = || {
            Error::new(
                "TIER_TRANSITION_UNAVAILABLE",
                "This revision is not enrolled in the governed 90 to 95 transition",
            )
        };
        let anchor = manifest.protection.as_ref().ok_or_else(unauthorized)?;
        let (mut trust, receipt) =
            self.protection_records(anchor, &self.load_records(&manifest)?)?;
        let authority = trust.authority.as_ref().ok_or_else(unauthorized)?;
        let history = receipt.governance.ok_or_else(unauthorized)?;
        if trust.policy.format != 1 || trust.policy.preferred_cap.is_some() {
            return Err(unauthorized());
        }
        trust.policy.format = 2;
        trust.policy.preferred_cap = Some(95);
        let new_rule = digest(&encode(&trust.policy)?);
        let proposal = Proposal {
            format: 1,
            arm: "ainpl".into(),
            lineage: authority.lineage.clone(),
            base_state: history.state,
            old_rule: trust.policy_sha256,
            new_rule: new_rule.clone(),
            candidate: digest(&encode(&draft.program)?),
            delta: DELTA.into(),
        };
        trust.policy_sha256 = new_rule;
        Ok((proposal, trust))
    }

    pub(crate) fn propose_tier_change(&self, draft: &Draft) -> Result<Value> {
        let (proposal, _) = self.prepare_transition(draft)?;
        Ok(json!({"proposal_id":canonical_hash(&proposal)?,"proposal":proposal}))
    }

    pub(crate) fn apply_tier_change(
        &self,
        tx: &str,
        draft: &Draft,
        indexes: (Calls, Calls),
        submitted: Proposal,
        decision: Decision,
    ) -> Result<Value> {
        let (proposal, trust) = self.prepare_transition(draft)?;
        let proposal_id = canonical_hash(&proposal)?;
        if submitted != proposal {
            return Err(Error::new(
                "TIER_PROPOSAL_MISMATCH",
                "Submitted proposal differs from the current exact transition",
            )
            .details(json!({"expected":proposal_id,"submitted":canonical_hash(&submitted)?})));
        }
        let authority = trust
            .authority
            .as_ref()
            .expect("prepared governed transition");
        authority.verify(&proposal_id, &decision)?;
        let trust_id = digest(&encode(&trust)?);
        let mut receipt = trust.prove(&draft.program, &trust_id, &self.local_solver()?)?;
        let state = authority.state(
            Some(&proposal.base_state),
            &proposal.new_rule,
            &proposal.candidate,
            Some(&proposal_id),
        )?;
        let transition = Transition {
            old_revision: draft.base.clone(),
            old_state: proposal.base_state.clone(),
            new_state: state.clone(),
            proposal,
            proposal_id: proposal_id.clone(),
            decision,
        };
        receipt.governance = Some(Governance {
            state,
            transition: Some(self.put(DIR, &transition)?),
        });
        let anchor = Protection {
            trust_sha256: self.put(DIR, &trust)?,
            receipt_sha256: self.put(DIR, &receipt)?,
        };
        let revision = self.publish(
            Some(&draft.base),
            &draft.program,
            indexes.0,
            indexes.1,
            Some(anchor),
        )?;
        let _ = self.rollback(tx);
        Ok(json!({"revision":revision,"proposal_id":proposal_id}))
    }

    pub(crate) fn protection_report(&self, revision: &str) -> Result<Value> {
        let manifest = self.manifest(revision)?;
        let Some(anchor) = &manifest.protection else {
            return Ok(json!({"protected":false,"revision":revision}));
        };
        let (trust, receipt) = self.protection_records(anchor, &self.load_records(&manifest)?)?;
        let mut report = json!({"protected":true,"revision":revision,"trust_sha256":anchor.trust_sha256,
                  "receipt_sha256":anchor.receipt_sha256,"trust":trust,"receipt":receipt});
        if let Some(id) = receipt.governance.and_then(|g| g.transition) {
            report["transition"] = self.get(DIR, &id)?;
        }
        Ok(report)
    }
}
