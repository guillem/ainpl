use ainpl::{
    lang::protected::{TierPolicy, verify},
    model::{Function, Param, Program, Ty},
};
use std::{env, fs, os::unix::fs::PermissionsExt, path::PathBuf};

fn fixture() -> (Program, TierPolicy) {
    let mut program = Program::default();
    for (id, takes_flag, body) in [
        (
            "policy",
            true,
            "let cap = if preferred then 90 else 80 in if requested < 0 then 0 else if requested > cap then cap else requested",
        ),
        ("standard", false, "100 - @policy(requested, false)"),
        ("preferred_quote", false, "100 - @policy(requested, true)"),
        (
            "dynamic",
            true,
            "100 - @policy(requested, requested >= 0 && @predicate(requested, preferred))",
        ),
        ("relay", true, "@dynamic(requested, preferred)"),
        ("predicate", true, "preferred"),
    ] {
        let mut params = vec![Param {
            name: "requested".into(),
            ty: Ty::Int,
        }];
        if takes_flag {
            params.push(Param {
                name: "preferred".into(),
                ty: Ty::Bool,
            });
        }
        let mut fun = Function {
            id: id.into(),
            module: "main".into(),
            name: id.into(),
            params,
            returns: if id == "predicate" { Ty::Bool } else { Ty::Int },
            body: body.into(),
            tests: vec![],
            contract: Default::default(),
        };
        if id == "predicate" {
            fun.contract.requires.push("requested >= 0".into());
            fun.contract.ensures.push("result == preferred".into());
        }
        program.functions.insert(id.into(), fun);
    }
    let policy = TierPolicy {
        format: 1,
        policy: "policy".into(),
        standard: "standard".into(),
        preferred: "preferred_quote".into(),
        dynamic: "dynamic".into(),
        relay: "relay".into(),
    };
    (program, policy)
}

fn z3() -> PathBuf {
    env::var_os("AINPL_Z3")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("z3"))
}

#[test]
#[ignore = "real Z3 conformance; run with --include-ignored"]
fn proof_tracks_short_circuit_contracts_across_boolean_callees() {
    let (mut program, policy) = fixture();
    // Passing false for a negative preferred request is observationally equivalent; the
    // helper that rejects negative inputs is short-circuited. The obligation covers results.
    let report = verify(&program, &policy, &z3()).unwrap();
    let relay = &report["roots"][4];
    assert_eq!(relay["violation_query"], "unsat");
    assert_eq!(
        relay["closure"],
        serde_json::json!(["dynamic", "policy", "predicate", "relay"])
    );

    program.functions.get_mut("dynamic").unwrap().body =
        "100 - @policy(requested, @predicate(requested, preferred))".into();
    let error = verify(&program, &policy, &z3()).unwrap_err();
    assert_eq!(error["entity"], "dynamic");
    let trap = &error["counterexample"]["interpreter"]["trap"];
    assert_eq!(trap["code"], "E_REQUIRES");
    assert_eq!(trap["entity"], "predicate");

    program
        .functions
        .get_mut("predicate")
        .unwrap()
        .contract
        .requires
        .clear();
    program
        .functions
        .get_mut("predicate")
        .unwrap()
        .contract
        .ensures
        .push("requested != 104729".into());
    let error = verify(&program, &policy, &z3()).unwrap_err();
    assert_eq!(error["counterexample"]["args"][0], 104729);
    assert_eq!(
        error["counterexample"]["interpreter"]["trap"]["code"],
        "E_ENSURES"
    );
}

#[test]
#[ignore = "real Z3 conformance; run with --include-ignored"]
fn proof_models_branch_locals_and_signed_wrapping() {
    let (mut program, policy) = fixture();
    program.functions.get_mut("relay").unwrap().body =
        "let v = if requested < 0 then (let a = -requested in -a) else (let b = requested * 3 in b - (requested + requested)) in @dynamic(v, preferred)".into();
    verify(&program, &policy, &z3()).unwrap();

    program.functions.get_mut("relay").unwrap().body =
        "if requested + 1 < requested then 0 else @dynamic(requested, preferred)".into();
    let error = verify(&program, &policy, &z3()).unwrap_err();
    assert_eq!(error["entity"], "relay");
    assert_eq!(error["counterexample"]["args"][0], i32::MAX);
    assert_eq!(error["counterexample"]["interpreter"]["returned"], 0);
}

#[test]
fn inconclusive_solver_cannot_issue_a_protected_receipt() {
    let (program, policy) = fixture();
    let dir = tempfile::tempdir().unwrap();
    let solver = dir.path().join("inconclusive");
    fs::write(
        &solver,
        "#!/bin/sh\nif test \"$1\" = -version; then echo test-solver; else echo unknown; fi\n",
    )
    .unwrap();
    fs::set_permissions(&solver, fs::Permissions::from_mode(0o700)).unwrap();
    let error = verify(&program, &policy, &solver).unwrap_err();
    assert_eq!(error["status"], "unverified");
    assert_eq!(error["reason"], "solver_unknown");
}
