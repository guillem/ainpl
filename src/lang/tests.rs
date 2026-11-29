use super::*;
use crate::model::{Contract, Param};
use Value::{Bool, Int};
use serde_json::json;
use std::process::Command;

fn function(id: &str, params: &[(&str, Ty)], returns: Ty, body: &str) -> Function {
    Function {
        id: id.into(),
        name: id.into(),
        module: "main".into(),
        params: params
            .iter()
            .map(|(s, t)| Param {
                name: s.to_string(),
                ty: t.clone(),
            })
            .collect(),
        returns,
        body: body.into(),
        contract: Contract::default(),
        tests: vec![],
    }
}

fn program(funcs: Vec<Function>) -> Program {
    Program {
        functions: funcs.into_iter().map(|f| (f.id.clone(), f)).collect(),
        ..Program::default()
    }
}

#[test]
fn static_locations_and_contract_scopes() {
    for (body, code, location) in [
        ("x + false", "E_TYPE", "body@4"),
        ("@absent()", "E_CALLEE", "body@0"),
        ("@f()", "E_ARITY", "body@0"),
        ("if x then 1 else 0", "E_TYPE", "body@3"),
        ("let result = 3 in result", "E_PARSE", "body@4"),
        ("result", "E_NAME", "body@0"),
        ("1\u{00ff}", "E_PARSE", "body@1"),
        ("2147483648", "E_PARSE", "body@0"),
        ("1 trailing", "E_PARSE", "body@2"),
    ] {
        let f = function("f", &[("x", Ty::Int)], Ty::Int, body);
        let d = check(&program(vec![f])).err().unwrap().remove(0);
        assert_eq!(
            (d.code.as_str(), d.location.as_str()),
            (code, location),
            "{body}"
        );
        if body == "x + false" {
            assert_eq!(
                (d.expected.as_deref(), d.actual.as_deref()),
                (Some("int"), Some("bool"))
            );
        }
    }
    let mut f = function("f", &[], Ty::Int, "7");
    f.contract.requires.push("result == 7".into());
    assert_eq!(check(&program(vec![f])).err().unwrap()[0].code, "E_NAME");
}

#[test]
fn canonical_projection_preserves_grouping_and_scopes() {
    for (src, normalized, expected) in [
        (
            " let x=4 in let x=x+x in x*2 ",
            "let x = 4 in let x = x + x in x * 2",
            16,
        ),
        (
            "(if true then 2 else 3)+4",
            "(if true then 2 else 3) + 4",
            6,
        ),
        ("9 -( 5 - 2)", "9 - (5 - 2)", 6),
        ("-(-2147483648)", "-2147483648", i32::MIN),
        ("-(0)", "0", 0),
        (
            "let x = (if true then 2 else 3) in -x",
            "let x = if true then 2 else 3 in -x",
            -2,
        ),
    ] {
        assert_eq!(canonical_expression(src).unwrap(), normalized);
        assert_eq!(canonical_expression(normalized).unwrap(), normalized);
        for body in [src, normalized] {
            let f = function("f", &[], Ty::Int, body);
            assert_eq!(
                check(&program(vec![f])).unwrap().run("f", &[]).unwrap(),
                Int(expected)
            );
        }
    }
    for body in ["(".repeat(1000), "1+".repeat(1000) + "1"] {
        assert!(canonical_expression(&body).is_err());
    }
    let compact = format!("{}+0", "a".repeat(65_534));
    assert!(
        canonical_expression(&compact)
            .unwrap_err()
            .contains("canonical expression")
    );
}

#[test]
fn checks_all_call_edges_including_contracts() {
    let mut f = function("f", &[], Ty::Int, "1");
    f.contract.ensures.push("@g()".into());
    let g = function("g", &[], Ty::Bool, "@f() == 1");
    let caller = function("a", &[], Ty::Bool, "@g()");
    let d = check(&program(vec![f, g, caller])).err().unwrap().remove(0);
    assert_eq!(d.code, "E_CYCLE");
    assert_eq!(d.related.len(), 2);
    assert!(d.related.contains(&"f".into()) && d.related.contains(&"g".into()));
}

#[test]
fn verifier_distinguishes_exhaustion_samples_and_witnesses() {
    let mut boolean = function("b", &[("x", Ty::Bool)], Ty::Bool, "!x");
    boolean.contract.requires.push("x".into());
    boolean.contract.ensures.push("!result".into());
    let mut int = function("i", &[("x", Ty::Int)], Ty::Int, "x");
    int.contract.ensures.push("result == x".into());
    let none = function("n", &[], Ty::Int, "5");
    let checked = check(&program(vec![boolean.clone(), int.clone(), none])).unwrap();
    let report = checked.verify("b");
    assert_eq!(report["status"], "proven");
    assert_eq!(report["inputs_examined"], 2);
    assert_eq!(report["inputs_admitted"], 1);
    assert_eq!(checked.verify("i")["status"], "unverified");
    assert_eq!(checked.verify("n")["status"], "no_contract");
    boolean.body = "x".into();
    int.body = "x + 1".into();
    int.contract.ensures = vec!["result > x".into()];
    let checked = check(&program(vec![boolean, int])).unwrap();
    for (id, arg) in [("b", json!(true)), ("i", json!(i32::MAX))] {
        let report = checked.verify(id);
        assert_eq!(report["status"], "disproven");
        assert_eq!(report["counterexample"]["args"][0], arg);
        assert_eq!(report["counterexample"]["diagnostic"]["code"], "E_ENSURES");
    }
}

#[test]
fn compiles_and_matches_a_real_wasm_engine() {
    let mut safe = function("safe", &[("x", Ty::Int)], Ty::Int, "let y = x * 3 in y + 1");
    safe.contract.requires = vec!["x >= 0".into()];
    safe.contract.ensures = vec!["result == x * 3 + 1".into()];
    let f = function(
        "f",
        &[("x", Ty::Int), ("b", Ty::Bool)],
        Ty::Int,
        "if b && x >= 0 then @safe(x) else let x = x - 1 in if b || x != 0 then -(x * 2) else 9",
    );
    let mut broken = function("broken", &[], Ty::Int, "3");
    broken.contract.ensures.push("result < 1".into());
    let mut ensure_call = function("ensure_call", &[("x", Ty::Int)], Ty::Int, "x");
    ensure_call
        .contract
        .ensures
        .push("result <= 0 || @safe(x) > 0".into());
    let checked = check(&program(vec![safe, f, broken, ensure_call])).unwrap();
    assert_eq!(
        checked.dependencies("ensure_call"),
        BTreeSet::from(["safe".into()])
    );
    let module = checked.wasm();
    assert_eq!(module, checked.wasm());
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("test.wasm");
    std::fs::write(&path, module).unwrap();
    let mut cases = vec![];
    for x in [i32::MIN, -42, -1, 0, 1, 2, 42, i32::MAX] {
        for b in [true, false] {
            let result = checked.run("f", &[Int(x), Bool(b)]).unwrap();
            cases.push(json!(["f", [x, i32::from(b)], result]));
        }
        for id in ["safe", "ensure_call"] {
            let expected = checked.run(id, &[Int(x)]).ok();
            cases.push(json!([id, [x], expected]));
        }
    }
    assert_eq!(checked.run("broken", &[]).unwrap_err().code, "E_ENSURES");
    cases.push(json!(["broken", [], null]));
    cases.push(json!(["f", [1, 2], null]));
    cases.push(json!(["f", [1, -1], null]));
    let script = r#"
        const fs = require('node:fs'), assert = require('node:assert/strict');
        const module_ = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
        assert.deepEqual(WebAssembly.Module.imports(module_), []);
        const exports_ = new WebAssembly.Instance(module_).exports;
        for (const [id, args, expected] of JSON.parse(process.argv[2])) {
          if (expected === null) assert.throws(() => exports_[id](...args), WebAssembly.RuntimeError);
          else assert.equal(exports_[id](...args), expected, JSON.stringify({id,args}));
        }
    "#;
    let output = Command::new("node")
        .arg("-e")
        .arg(script)
        .arg(path)
        .arg(json!(cases).to_string())
        .output()
        .expect("Node.js is required for the differential Wasm test");
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

#[test]
fn an_interpreter_budget_is_never_a_proof() {
    let mut funcs = vec![function("f0", &[], Ty::Int, "1")];
    for i in 1..20 {
        let body = format!("@f{p}() + @f{p}()", p = i - 1);
        funcs.push(function(&format!("f{i}"), &[], Ty::Int, &body));
    }
    let last = funcs.last_mut().unwrap();
    last.contract.ensures.push("result > 0".into());
    let checked = check(&program(funcs)).unwrap();
    let result = checked.verify("f19");
    assert_eq!(result["status"], "unverified");
    assert_eq!(result["incomplete"]["code"], "E_FUEL");
}

#[test]
fn verification_counts_vacuity_and_detects_undefined_entry_clauses() {
    let mut never = function("never", &[("b", Ty::Bool)], Ty::Bool, "b");
    never.contract.requires.push("false".into());
    let mut caller = function("caller", &[], Ty::Bool, "true");
    caller.contract.requires.push("@never(true)".into());
    let checked = check(&program(vec![never, caller])).unwrap();
    let vacuous = checked.verify("never");
    assert_eq!(vacuous["status"], "proven");
    assert_eq!(vacuous["vacuous"], true);
    assert_eq!(vacuous["inputs_examined"], 2);
    assert_eq!(vacuous["inputs_admitted"], 0);
    let failed = checked.verify("caller");
    assert_eq!(failed["status"], "disproven");
    assert_eq!(failed["inputs_completed"], 0);
    assert!(failed.get("inputs_admitted").is_none());
    assert_eq!(failed["counterexample"]["diagnostic"]["entity"], "never");
}

#[test]
fn reordered_constructors_invalidate_numeric_tags() {
    let mut old = program(vec![function(
        "f",
        &[],
        Ty::Named("opt".into()),
        "#some(17)",
    )]);
    old.types.insert("opt".into(),serde_json::from_value(json!({
        "id":"opt","name":"opt","module":"main","cases":[{"id":"none","name":"None"},{"id":"some","name":"Some","payload":"int"}]
    })).unwrap());
    let checked = check(&old).unwrap();
    let mut new = old.clone();
    new.types.get_mut("opt").unwrap().cases.reverse();
    let (updated, reused) = incremental::check(&new, Some((&old, &checked))).unwrap();
    assert_eq!(reused, 0);
    assert_eq!(
        updated.run("f", &[]).unwrap(),
        checked.run("f", &[]).unwrap()
    );
    assert_ne!(updated.wasm(), checked.wasm());
    assert_eq!(updated.wasm(), check(&new).unwrap().wasm());
}
