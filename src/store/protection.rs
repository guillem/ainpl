//! An opted-in store inherits its immutable publication rule from its current revision.
//! Policy, local solver selection and proof receipts are outside the editable Program.
use super::{Error, Result, Store, digest, encode, replace};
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
        })
    }
}

impl Store {
    /// Local administrative command. There is deliberately no policy mutator in the transaction protocol.
    pub fn protect_tier(&self, policy: TierPolicy, solver: &Path) -> Result<Value> {
        let _lock = self.lock()?;
        let base = self.head()?;
        let manifest = self.manifest(&base)?;
        if manifest.protection.is_some() {
            return Err(Error::new(
                "ALREADY_PROTECTED",
                "This store already has a trusted publication rule",
            ));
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
        };
        let trust_id = digest(&encode(&trust)?);
        let receipt = trust.prove(&program, &trust_id, &solver)?;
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
        {
            return Err(unavailable(
                "The revision's receipt does not bind its exact program, trust and verifier",
            ));
        }
        Ok((trust, receipt))
    }

    pub(super) fn recheck_protection(
        &self,
        anchor: &Protection,
        base: &Program,
        candidate: &Program,
    ) -> Result<Protection> {
        let (trust, _) = self.protection_records(anchor, base)?;
        let local = fs::read(self.path(SOLVER_PATH))
            .map_err(|err| unavailable(format!("Read local solver path: {err}")))?;
        let solver: PathBuf = serde_json::from_slice(&local)
            .map_err(|err| unavailable(format!("Invalid local solver path: {err}")))?;
        let receipt = trust.prove(candidate, &anchor.trust_sha256, &solver)?;
        Ok(Protection {
            trust_sha256: anchor.trust_sha256.clone(),
            receipt_sha256: self.put(DIR, &receipt)?,
        })
    }

    pub(crate) fn protection_report(&self, revision: &str) -> Result<Value> {
        let manifest = self.manifest(revision)?;
        let Some(anchor) = &manifest.protection else {
            return Ok(json!({"protected":false,"revision":revision}));
        };
        let (trust, receipt) = self.protection_records(anchor, &self.load_records(&manifest)?)?;
        Ok(
            json!({"protected":true,"revision":revision,"trust_sha256":anchor.trust_sha256,
                  "receipt_sha256":anchor.receipt_sha256,"trust":trust,"receipt":receipt}),
        )
    }
}
