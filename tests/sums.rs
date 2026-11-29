use ainpl::{
    lang,
    model::{Function, Program, Value},
};
use serde_json::{Value as Json, json};
use std::process::Command;

fn func(id: &str, params: &[(&str, &str)], returns: &str, body: &str) -> Function {
    serde_json::from_value(json!({"id":id,"name":id,"module":"main",
        "params":params.iter().map(|(n,t)|json!({"name":n,"ty":t})).collect::<Vec<_>>(),
        "returns":returns,"body":body}))
    .unwrap()
}

fn fixture() -> Program {
    let mut p = Program::default();
    for (id, cases) in [
        (
            "maybe",
            json!([{"id":"none","name":"None"},{"id":"some","name":"Some","payload":"int"}]),
        ),
        (
            "outcome",
            json!([{"id":"ok","name":"Ok","payload":"int"},{"id":"err","name":"Error","payload":"bool"}]),
        ),
        (
            "colors",
            json!([{"id":"red","name":"Red"},{"id":"green","name":"Green"},{"id":"blue","name":"Blue"}]),
        ),
    ] {
        p.types.insert(
            id.into(),
            serde_json::from_value(json!({"id":id,"name":id,"module":"main","cases":cases}))
                .unwrap(),
        );
    }
    let mut classify = func(
        "classify",
        &[("v", "maybe")],
        "outcome",
        "match v { #some(n) => if n >= 0 then #ok(n) else #err(false), #none() => #err(true) }",
    );
    classify
        .contract
        .ensures
        .push("match result { #err(b) => b == (v == #none()), #ok(x) => x >= 0 }".into());
    let mut guard = func("guard", &[("v", "maybe")], "maybe", "v");
    guard.contract.requires.push("v != #none()".into());
    guard
        .contract
        .ensures
        .push("result != #some(-2147483648)".into());
    for f in [
        guard,
        classify,
        func(
            "make",
            &[("v", "int"), ("keep", "bool")],
            "maybe",
            "if keep then #some(v) else #none()",
        ),
        func(
            "scan",
            &[("v", "int"), ("keep", "bool")],
            "int",
            "let m = @make(v, keep) in match @classify(m) { #ok(v) => v, #err(keep) => if keep then -1 else -2 }",
        ),
        func("identity", &[("r", "outcome")], "outcome", "r"),
        func(
            "color",
            &[("c", "colors")],
            "int",
            "match c { #blue() => 2, #red() => 0, #green() => 1 }",
        ),
        func("eq", &[("a", "maybe"), ("b", "maybe")], "bool", "a == b"),
        func(
            "old",
            &[("match", "int")],
            "int",
            "let offset = match - 1 in offset + match",
        ),
    ] {
        p.functions.insert(f.id.clone(), f);
    }
    p
}

fn val(v: Json) -> Value {
    serde_json::from_value(v).unwrap()
}

#[test]
fn finite_sum_proofs_cover_the_whole_product_including_boolean_payloads() {
    let mut p = fixture();
    p.functions.remove("color");
    let mut f = func("safe", &[("c", "colors"), ("b", "bool")], "bool", "b");
    f.contract.ensures.push("result == b".into());
    p.functions.insert(f.id.clone(), f);
    // Three nullary cases and both Boolean payloads give five distinct values.
    p.types.get_mut("colors").unwrap().cases.push(
        serde_json::from_value(json!({"id":"custom","name":"Custom","payload":"bool"})).unwrap(),
    );
    let report = lang::check(&p).unwrap().verify("safe");
    assert_eq!(report["method"], "exhaustive_finite_domain");
    assert_eq!(report["status"], "proven");
    assert_eq!(report["inputs_examined"], 10);
    assert_eq!(report["inputs_admitted"], 10);
    let f = p.functions.get_mut("safe").unwrap();
    f.contract.ensures = vec!["c != #custom(true) || !b".into()];
    let report = lang::check(&p).unwrap().verify("safe");
    assert_eq!(report["status"], "disproven");
    assert_eq!(
        report["counterexample"]["args"],
        json!([{"case":"custom","payload":true},true])
    );

    let f = p.functions.get_mut("safe").unwrap();
    f.contract.requires.push("false".into());
    assert_eq!(lang::check(&p).unwrap().verify("safe")["vacuous"], true);
    let f = p.functions.get_mut("safe").unwrap();
    f.params.extend((0..6).map(|i| ainpl::model::Param {
        name: format!("extra{i}"),
        ty: ainpl::model::Ty::Bool,
    }));
    let too_many = lang::check(&p).unwrap().verify("safe");
    assert_eq!(too_many["status"], "unverified");
    assert_eq!(too_many["method"], "sampled_inputs");
    assert_eq!(
        lang::check(&p).unwrap().verify("guard")["method"],
        "sampled_inputs"
    );
}

#[test]
fn constructors_scopes_contracts_and_packed_wasm_values() {
    let p = fixture();
    let checked = lang::check(&p).unwrap();
    assert_eq!(
        checked.run("old", &[Value::Int(10)]).unwrap(),
        Value::Int(19)
    );
    for (x, keep, expected) in [
        (i32::MAX, true, i32::MAX),
        (i32::MIN, true, -2),
        (314, false, -1),
    ] {
        assert_eq!(
            checked
                .run("scan", &[Value::Int(x), Value::Bool(keep)])
                .unwrap(),
            Value::Int(expected)
        );
    }
    for (case, payload, out) in [
        ("none", None, json!({"case":"err","payload":true})),
        (
            "some",
            Some(i32::MIN),
            json!({"case":"err","payload":false}),
        ),
        ("some", Some(17), json!({"case":"ok","payload":17})),
    ] {
        let arg = val(json!({"case":case,"payload":payload}));
        assert_eq!(checked.run("classify", &[arg]).unwrap(), val(out));
    }
    for (input, code) in [
        (json!({"case":"none"}), "E_REQUIRES"),
        (json!({"case":"some","payload":i32::MIN}), "E_ENSURES"),
    ] {
        assert_eq!(checked.run("guard", &[val(input)]).unwrap_err().code, code);
    }
    for bad in [
        json!({"case":"none","payload":false}),
        json!({"case":"some"}),
        json!({"case":"some","payload":false}),
        json!({"case":"unknown"}),
        json!({"case":"ok","payload":4}),
        json!(0),
    ] {
        assert_eq!(
            checked.run("classify", &[val(bad)]).unwrap_err().code,
            "E_TYPE"
        );
    }
    assert_eq!(
        checked.type_dependencies("scan"),
        ["maybe".to_string(), "outcome".into()].into()
    );
    assert_eq!(
        checked.dependencies("scan"),
        ["classify".to_string(), "make".into()].into()
    );
    let dir = tempfile::tempdir().unwrap();
    let wasm = dir.path().join("sums.wasm");
    std::fs::write(&wasm, checked.wasm()).unwrap();
    let js = r#"
        const assert=require('node:assert/strict'),fs=require('node:fs');
        const w=new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync(process.argv[1]))).exports;
        const pack=(tag,payload)=>BigInt(tag)<<32n | BigInt.asUintN(32,BigInt(payload));
        for(const x of [-2147483648,-1,0,4,2147483647]) {
            assert.equal(w.make(x,1),pack(1,x)); assert.equal(w.make(x,0),0n);
            assert.equal(w.classify(pack(1,x)),x < 0 ? pack(1,0):pack(0,x));
            assert.equal(w.scan(x,1),x<0?-2:x); assert.equal(w.scan(x,0),-1);
            assert.equal(w.eq(pack(1,x),pack(1,x)),1); assert.equal(w.eq(pack(1,x),0n),0);
        }
        assert.equal(w.classify(0n),pack(1,1)); assert.equal(w.identity(pack(0,-1)),pack(0,-1));
        assert.equal(w.identity(pack(1,0)),pack(1,0)); assert.equal(w.identity(pack(1,1)),pack(1,1));
        for(const bad of [0n,pack(1,-2147483648)]) assert.throws(()=>w.guard(bad),WebAssembly.RuntimeError);
        assert.equal(w.guard(pack(1,42)),pack(1,42));
        for(const n of [0,1,2]) assert.equal(w.color(pack(n,0)),n);
        for(const n of [1n,pack(2,0),-1n]) assert.throws(()=>w.classify(n),WebAssembly.RuntimeError);
        for(const n of [pack(1,2),pack(1,-1),pack(2,0)]) assert.throws(()=>w.identity(n),WebAssembly.RuntimeError);
    "#;
    let result = Command::new("node")
        .arg("-e")
        .arg(js)
        .arg(wasm)
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
}

#[test]
fn mismatched_sums_and_incomplete_matches_have_structured_errors() {
    for (body, code) in [
        ("match v { #none() => 0 }", "E_MATCH_MISSING"),
        ("match v { }", "E_MATCH_MISSING"),
        (
            "match v { #none() => 0, #none() => 0 }",
            "E_MATCH_DUPLICATE",
        ),
        ("match v { #ok(x) => x }", "E_MATCH_CASE"),
        ("match v { #some() => 0 }", "E_PATTERN_ARITY"),
        ("match v { #none(x) => x }", "E_PATTERN_ARITY"),
        ("match v { #some(x) => x, #none() => x }", "E_NAME"),
        ("match v { #none() => 0, #some(x) => false }", "E_TYPE"),
        ("match 0 { #none() => 3 }", "E_MATCH_TYPE"),
        ("#some(false)", "E_TYPE"),
        ("#bad()", "E_CONSTRUCTOR"),
        ("#none(0)", "E_CONSTRUCTOR_ARITY"),
        ("if v == #ok(0) then 1 else 2", "E_TYPE"),
        ("if v + 1 == 2 then 1 else 2", "E_TYPE"),
    ] {
        let mut p = fixture();
        p.functions.insert(
            "casecheck".into(),
            func("casecheck", &[("v", "maybe")], "int", body),
        );
        let e = lang::check(&p).err().unwrap().remove(0);
        assert_eq!(e.code, code, "{body}: {e:?}");
        assert_eq!(e.entity, "casecheck");
        assert!(e.location.starts_with("body@"));
    }
}

#[test]
fn sums_in_local_expressions_are_outside_the_smt_fragment() {
    let mut p = fixture();
    let mut f = func("local", &[], "bool", "let x = #some(1) in x != #none()");
    f.contract.ensures = vec!["result".into()];
    p.functions.insert(f.id.clone(), f);
    for id in ["local", "classify"] {
        let r = lang::smt::verify(&p, id, std::path::Path::new("/unavailable-z3"), 250).unwrap();
        assert_eq!(r["status"], "unverified", "{r}");
        assert_eq!(r["reason"], "unsupported_sum_types", "{r}");
    }
    let source = "match #some(1){#some(value)=>value,#none()=>0}";
    let cleaned = lang::canonical_expression(source).unwrap();
    assert_eq!(
        cleaned,
        "match #some(1) { #some(value) => value, #none() => 0 }"
    );
    assert_eq!(lang::canonical_expression(&cleaned).unwrap(), cleaned);
}
