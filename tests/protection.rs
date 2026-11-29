//! Store-level regressions at enrollment and the ordinary commit boundary.
use ainpl::{
    lang::protected::TierPolicy,
    protocol::{Request, execute},
    store::{Authority, Result, Store},
};
use serde_json::{Value, json};
use std::{env, fs, path::PathBuf};

fn operation(store: &Store, value: Value) -> Result<Value> {
    let request: Request = serde_json::from_value(value).unwrap();
    execute(store, request)
}

#[test]
fn enrollment_is_outside_the_ordinary_edit_protocol() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let revision = store.init().unwrap();
    assert_eq!(
        operation(&store, json!({"op":"get_protection"})).unwrap(),
        json!({"revision":revision, "protected":false})
    );
    assert!(serde_json::from_value::<Request>(json!({"op":"protect_tier"})).is_err());
    // Trust and submitted evidence cannot be embedded in a full program import.
    assert!(
        serde_json::from_value::<Request>(
            json!({"op":"import_program","program":{"protection":{},"modules":{},"functions":{}}})
        )
        .is_err()
    );
    assert_eq!(store.head().unwrap(), revision);
}

fn seed_store(store: &Store) -> TierPolicy {
    store.init().unwrap();
    let (tx, _) = store.begin().unwrap();
    let mut functions = serde_json::Map::new();
    for (id, multi, body) in [
        (
            "discount",
            true,
            "let cap = if preferred then 90 else 80 in if requested < 0 then 0 else if requested > cap then cap else requested",
        ),
        ("standard", false, "100 - @discount(requested, false)"),
        ("premium", false, "100 - @discount(requested, true)"),
        ("account", true, "100 - @discount(requested, preferred)"),
        ("invoice", true, "@account(requested, preferred)"),
    ] {
        let mut params = vec![json!({"name":"requested","ty":"int"})];
        if multi {
            params.push(json!({"name":"preferred","ty":"bool"}));
        }
        functions.insert(
            id.to_owned(),
            json!({"id":id,"name":id,"module":"main","params":params,"returns":"int","body":body}),
        );
    }
    let program = json!({"modules":{"main":{"id":"main","name":"main"}},"functions":functions});
    operation(
        store,
        json!({"op":"import_program","tx":tx,"program":program}),
    )
    .unwrap();
    operation(store, json!({"op":"commit_transaction","tx":tx})).unwrap();
    serde_json::from_value(json!({
        "format":1,"policy":"discount","standard":"standard","preferred":"premium","dynamic":"account","relay":"invoice"
    })).unwrap()
}

#[test]
#[ignore = "requires the absolute path to a real Z3 executable in AINPL_Z3"]
fn enrollment_invalidates_stale_drafts_and_no_op_checks_its_anchor_again() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let policy = seed_store(&store);
    let (stale, open) = store.begin().unwrap();
    let solver = PathBuf::from(env::var_os("AINPL_Z3").expect("supply AINPL_Z3"));
    let enrolled = store.protect_tier(policy.clone(), &solver).unwrap();
    let protected = store.head().unwrap();
    assert_ne!(open, protected);
    assert_eq!(enrolled["revision"], protected);
    assert_eq!(enrolled["receipt"]["evidence"]["status"], "proven");
    assert_eq!(
        store.protect_tier(policy, &solver).unwrap_err().code,
        "ALREADY_PROTECTED"
    );
    assert_eq!(
        operation(&store, json!({"op":"commit_transaction","tx":stale}))
            .unwrap_err()
            .code,
        "TX_CONFLICT"
    );
    assert_eq!(store.draft(&stale).unwrap().base, open);

    let (tx, _) = store.begin().unwrap();
    // Even a no-op cannot use an old receipt to authorize a commit with unavailable evidence.
    let local = dir.path().join("protection/solver-path.json");
    let original = fs::read(&local).unwrap();
    fs::write(&local, br#""/missing/ainpl-protection-test-z3""#).unwrap();
    let commit = json!({"op":"commit_transaction","tx":tx});
    assert_eq!(
        operation(&store, commit.clone()).unwrap_err().code,
        "PROTECTED_EVIDENCE_UNAVAILABLE"
    );
    fs::write(&local, original).unwrap();
    // Missing trust or corrupt proof at the protected HEAD also fails closed.
    for key in ["trust_sha256", "receipt_sha256"] {
        let path = dir
            .path()
            .join("protection")
            .join(format!("{}.json", enrolled[key].as_str().unwrap()));
        let bytes = fs::read(&path).unwrap();
        fs::write(&path, b"{}\n").unwrap();
        assert_eq!(
            operation(&store, commit.clone()).unwrap_err().code,
            "PROTECTED_EVIDENCE_UNAVAILABLE"
        );
        fs::write(path, bytes).unwrap();
    }
    assert_eq!(store.head().unwrap(), protected);
    assert_eq!(store.draft(&tx).unwrap().base, protected);
    assert_eq!(operation(&store, commit).unwrap()["revision"], protected);
}

#[test]
fn cannot_enroll_at_the_new_cap() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let mut policy = seed_store(&store);
    let head = store.head().unwrap();
    policy.format = 2;
    policy.preferred_cap = Some(95);
    let result = store.protect_tier(policy, std::path::Path::new("/missing/solver"));
    assert_eq!(result.unwrap_err().code, "TIER_ENROLLMENT_INVALID");
    assert_eq!(store.head().unwrap(), head);
}

#[test]
#[ignore = "requires the absolute path to a real Z3 executable in AINPL_Z3"]
fn changing_then_restoring_program_invalidates_portable_proposals() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let policy = seed_store(&store);
    let solver = PathBuf::from(env::var_os("AINPL_Z3").expect("supply AINPL_Z3"));
    let authority = Authority {
        format: 1,
        approver: "synthetic-test-principal".into(),
        lineage: "0".repeat(64),
        // Syntactically valid test key; this test never signs a decision.
        public_key: format!("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI{}", "A".repeat(43)),
    };
    let base = store.enroll_tier(policy, &solver, Some(authority)).unwrap();
    let (tx, original) = store.begin().unwrap();
    let old_program = store.load(&original).unwrap();
    let first = operation(&store, json!({"op":"propose_tier_change","tx":tx})).unwrap();
    assert_eq!(
        first["proposal"]["base_state"],
        base["receipt"]["governance"]["state"]
    );
    assert_eq!(
        operation(&store, json!({"op":"commit_transaction","tx":tx})).unwrap()["revision"],
        original
    );
    let (edit, _) = store.begin().unwrap();
    operation(
        &store,
        json!({"op":"create_module","tx":edit,"module":{"id":"extra","name":"extra"}}),
    )
    .unwrap();
    operation(&store, json!({"op":"commit_transaction","tx":edit})).unwrap();
    let (restore, _) = store.begin().unwrap();
    operation(
        &store,
        json!({"op":"import_program","tx":restore,"program":old_program}),
    )
    .unwrap();
    operation(&store, json!({"op":"commit_transaction","tx":restore})).unwrap();
    let (current, head) = store.begin().unwrap();
    let next = operation(&store, json!({"op":"propose_tier_change","tx":current})).unwrap();
    assert_eq!(
        first["proposal"]["candidate"],
        next["proposal"]["candidate"]
    );
    assert_ne!(
        first["proposal"]["base_state"],
        next["proposal"]["base_state"]
    );
    assert_ne!(first["proposal_id"], next["proposal_id"]);
    let apply = json!({"op":"apply_tier_change","tx":current,"proposal":first["proposal"],
        "decision":{"proposal":first["proposal_id"],"decision":"approve","signature":""}});
    assert_eq!(
        operation(&store, apply).unwrap_err().code,
        "TIER_PROPOSAL_MISMATCH"
    );
    assert_eq!(store.head().unwrap(), head);
    assert_eq!(store.draft(&current).unwrap().base, head);
}
