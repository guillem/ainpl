use ainpl::{
    lang::smt,
    model::{Contract, Function, Param, Program, Ty},
};
use serde_json::{Value as Json, json};
use std::{
    env, fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    process::Command,
};

fn function(
    params: &[(&str, Ty)],
    returns: Ty,
    body: &str,
    requires: &[&str],
    ensures: &[&str],
) -> Function {
    Function {
        id: "test".into(),
        name: "fn_test".into(),
        module: "main".into(),
        params: params
            .iter()
            .map(|(name, ty)| Param {
                name: name.to_string(),
                ty: ty.clone(),
            })
            .collect(),
        returns,
        body: body.into(),
        contract: Contract {
            requires: requires.iter().map(|s| s.to_string()).collect(),
            ensures: ensures.iter().map(|s| s.to_string()).collect(),
        },
        tests: vec![],
    }
}

fn program(f: Function) -> Program {
    Program {
        functions: [(f.id.clone(), f)].into(),
        ..Program::default()
    }
}

fn real(f: Function) -> Json {
    let z3 = env::var_os("AINPL_Z3")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("z3"));
    smt::verify(&program(f), "test", &z3, 10_000).unwrap()
}

#[test]
#[ignore = "real Z3 conformance; run cargo test --test smt -- --ignored"]
fn real_solver_proves_signed_and_boolean_terms_and_detects_vacuity() {
    let p = &[("x", Ty::Int), ("y", Ty::Int), ("p0", Ty::Bool)];
    let f = function(
        p,
        Ty::Int,
        "let r = -x in let x = x * 2 in if p0 && !(x == y) then r + x else y - r",
        &["x >= -5 || y < 9"],
        &[
            "if p0 && x * 2 != y then result == x else result == y + x",
            "(result > y || result <= y) && (x >= y || x < y)",
        ],
    );
    let r = real(f);
    assert_eq!(r["status"], "proven", "{r}");
    assert_eq!(r["entry_query"], "sat");
    assert_eq!(r["violation_query"], "unsat");
    assert_eq!(r["vacuous"], false);
    let r = real(function(p, Ty::Int, "-x", &["x >= 0", "x < 0"], &["false"]));
    assert_eq!(r["status"], "proven", "{r}");
    assert_eq!(r["vacuous"], true);
    assert_eq!(r["entry_query"], "unsat");
    assert!(r.get("violation_query").is_none());

    let r = real(function(
        &[("x", Ty::Int)],
        Ty::Bool,
        "x <= 10",
        &["x < 2147483647"],
        &["result == (x + 1 <= 11)"],
    ));
    assert_eq!(r["status"], "proven", "{r}");
}

#[test]
#[ignore = "real Z3 conformance; run cargo test --test smt -- --ignored"]
fn real_models_replay_in_both_backends_including_signed_overflow() {
    for (f, args) in [
        (
            function(
                &[("x", Ty::Int), ("b", Ty::Bool)],
                Ty::Int,
                "x + 1",
                &["!b"],
                &["result > x"],
            ),
            json!([2147483647, false]),
        ),
        (
            function(&[("x", Ty::Int)], Ty::Int, "x - 1", &[], &["result < x"]),
            json!([-2147483648_i32]),
        ),
        (
            function(&[], Ty::Bool, "false", &[], &["result"]),
            json!([]),
        ),
    ] {
        let r = real(f);
        assert_eq!(r["status"], "disproven", "{r}");
        assert_eq!(r["counterexample"]["args"], args);
        assert_eq!(r["counterexample"]["diagnostic"]["code"], "E_ENSURES");
        assert_eq!(
            r["counterexample"]["replay"],
            json!({"interpreter":"postcondition_failed","wasm":"trapped"})
        );
    }
}

fn fake_solver(temp: &Path, body: &str) -> PathBuf {
    let path = temp.join("mock-z3");
    fs::write(
        &path,
        format!(
            "#!/bin/sh\nif test \"$1\" = '-version'; then echo 'Z3 test stub'; exit 0; fi\n{body}\n"
        ),
    )
    .unwrap();
    fs::set_permissions(&path, fs::Permissions::from_mode(0o700)).unwrap();
    path
}

#[test]
fn incomplete_evidence_never_establishes_a_contract() {
    let p = program(function(
        &[("x", Ty::Int)],
        Ty::Int,
        "x",
        &[],
        &["result == x"],
    ));
    let dir = tempfile::tempdir().unwrap();
    for (script, timeout, reason) in [
        (
            "echo unknown; echo '(:reason-unknown \"incomplete\")'",
            5000,
            "solver_unknown",
        ),
        ("exec sleep 5", 20, "timeout"),
        ("echo 'invalid response'", 5000, "solver_output"),
        ("echo 'fatal error' >&2; exit 1", 5000, "subprocess_error"),
        (
            "if grep -q '(get-value' \"$2\"; then echo sat; echo '((p0 #x00000000))'; else echo sat; echo '(:reason-unknown \"\")'; fi",
            5000,
            "replay_mismatch",
        ),
        (
            "if grep -q '(get-value' \"$2\"; then echo sat; echo '((p0 true))'; else echo sat; echo '(:reason-unknown \"\")'; fi",
            5000,
            "invalid_model",
        ),
    ] {
        let stub = fake_solver(dir.path(), script);
        let r = smt::verify(&p, "test", &stub, timeout).unwrap();
        assert_eq!(r["status"], "unverified", "{r}");
        assert_eq!(r["reason"], reason, "{r}");
    }
}

#[test]
fn unsupported_missing_solver_and_errors_are_distinct() {
    let absent = Path::new("/no-such-z3-solver");
    let mut f = function(&[], Ty::Int, "0", &[], &[]);
    assert_eq!(
        smt::verify(&program(f.clone()), "test", absent, 1000).unwrap()["status"],
        "no_contract"
    );
    f.contract.ensures.push("result == 0".into());
    let r = smt::verify(&program(f.clone()), "test", absent, 1000).unwrap();
    assert_eq!(r["status"], "unverified");
    assert_eq!(r["reason"], "solver_unavailable");
    let mut p = program(f.clone());
    p.functions
        .get_mut("test")
        .unwrap()
        .contract
        .requires
        .push("false && @unreachable() == 0".into());
    f.id = "unreachable".into();
    f.name = "other".into();
    p.functions.insert(f.id.clone(), f);
    let r = smt::verify(&p, "test", absent, 1000).unwrap();
    assert_eq!(r["status"], "unverified");
    assert_eq!(r["reason"], "unsupported_calls");
    assert!(smt::verify(&p, "missing", absent, 1000).is_err());
    p.functions.get_mut("test").unwrap().body = "true".into();
    assert_eq!(
        smt::verify(&p, "test", absent, 1000).unwrap_err()[0].code,
        "E_TYPE"
    );
}

#[test]
fn cli_consumes_an_export_and_distinguishes_open_evidence() {
    let p = program(function(&[], Ty::Int, "1", &[], &[]));
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("snapshot.json");
    fs::write(&file, serde_json::to_vec(&p).unwrap()).unwrap();
    let r = Command::new(env!("CARGO_BIN_EXE_ainpl-smt"))
        .arg(file)
        .arg("test")
        .output()
        .unwrap();
    assert_eq!(r.status.code(), Some(2));
    let report: Json = serde_json::from_slice(&r.stdout).unwrap();
    assert_eq!(report["status"], "no_contract");
}
