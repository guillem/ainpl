use ainpl::{
    protocol::{Request, Session, execute},
    store::Store,
};
use serde_json::{Value, json};
use std::fs;
fn req(v: Value) -> Request {
    serde_json::from_value(v).unwrap()
}

#[test]
fn type_declarations_are_stable_indexed_entities_and_require_exhaustive_migrations() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let call = |v: Value| execute(&store, req(v)).unwrap();
    let root = call(json!({"op":"init"}))["revision"].clone();
    let tx = call(json!({"op":"begin_transaction"}))["tx"].clone();
    let snapshot: Value = serde_json::from_str(include_str!("../examples/sums.json")).unwrap();
    for ty in snapshot["types"].as_object().unwrap().values() {
        call(json!({"op":"create_type","tx":tx,"declaration":ty}));
    }
    for f in snapshot["functions"].as_object().unwrap().values() {
        call(json!({"op":"create_function","tx":tx,"function":f}));
    }
    let rev = call(json!({"op":"commit_transaction","tx":tx}))["revision"].clone();
    let manifest: Value = serde_json::from_slice(
        &fs::read(
            dir.path()
                .join("revisions")
                .join(format!("{}.json", rev.as_str().unwrap())),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(manifest["format"], 3);
    assert_eq!(manifest["constructors"]["credit"], "credit_option");
    assert_eq!(
        call(json!({"op":"get_type_dependencies","id":"classify"})),
        json!(["credit_option", "credit_result"])
    );
    let context = call(json!({"op":"get_context","id":"classify"}));
    assert_eq!(context["types"].as_array().unwrap().len(), 2);
    assert_eq!(
        call(json!({"op":"get_impact","id":"credit"}))["affected"],
        json!(["classify", "credit", "credit_option", "lookup", "read"])
    );
    assert_eq!(
        call(json!({"op":"inspect_symbol","id":"credit"}))["type"],
        "credit_option"
    );
    assert_eq!(
        call(json!({"op":"list_types","revision":root}))
            .as_array()
            .unwrap()
            .len(),
        2
    );
    let tests = call(json!({"op":"validate"}));
    assert_eq!(tests["valid"], true, "{tests}");
    let tx = call(json!({"op":"begin_transaction"}))["tx"].clone();
    let mut session = Session::default();
    let mut validate = || {
        session
            .execute(&store, req(json!({"op":"validate","tx":tx,"profile":true})))
            .unwrap()
    };
    validate();
    call(json!({"op":"rename_symbol","tx":tx,"id":"credit","name":"Balance"}));
    call(json!({"op":"rename_symbol","tx":tx,"id":"credit_option","name":"MaybeBalance"}));
    let renamed = validate();
    assert_eq!(renamed["valid"], true);
    assert_eq!(renamed["work"]["evidence_reused"], 0);
    let mut cases = call(json!({"op":"inspect_symbol","tx":tx,"id":"credit_option"}))["cases"]
        .as_array()
        .unwrap()
        .clone();
    cases.push(json!({"id":"pending_credit","name":"Pending"}));
    call(json!({"op":"update_type_cases","tx":tx,"id":"credit_option","cases":cases}));
    let r = validate();
    assert_eq!(r["valid"], false);
    assert!(
        r["diagnostics"]
            .as_array()
            .unwrap()
            .iter()
            .any(|d| d["entity"] == "classify")
    );
    assert!(execute(&store, req(json!({"op":"commit_transaction","tx":tx}))).is_err());
    call(
        json!({"op":"replace_implementation","tx":tx,"id":"classify",
        "body":"match entry { #absent() => #invalid(true), #credit(n) => #ok_credit(n), #pending_credit() => #invalid(true) }"}),
    );
    assert_eq!(validate()["valid"], true);
    let next = call(json!({"op":"commit_transaction","tx":tx}))["revision"].clone();
    assert_eq!(
        call(json!({"op":"run","id":"classify","args":[{"case":"pending_credit"}]})),
        json!({"case":"invalid","payload":true})
    );
    assert_eq!(
        call(json!({"op":"inspect_symbol","revision":rev,"id":"credit"}))["name"],
        "Credit"
    );
    let diff = call(json!({"op":"diff_revisions","from":rev,"to":next}));
    assert!(
        diff["changes"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x["kind"] == "type"
                && x["id"] == "credit_option"
                && x["fields"] == json!(["cases", "name"]))
    );
}

#[test]
fn declarations_and_variant_arguments_reject_invalid_data_without_changing_head() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let call = |v: Value| execute(&store, req(v)).unwrap();
    call(json!({"op":"init"}));
    let tx = call(json!({"op":"begin_transaction"}))["tx"].clone();
    let mut program: Value = serde_json::from_str(include_str!("../examples/sums.json")).unwrap();
    call(json!({"op":"import_program","tx":tx,"program":program}));
    for value in [
        json!({"case":"credit"}),
        json!({"case":"credit","payload":true}),
        json!({"case":"absent","payload":8}),
        json!({"case":"ok_credit","payload":42}),
    ] {
        let e = execute(
            &store,
            req(json!({"op":"run","tx":tx,"id":"classify","args":[value]})),
        )
        .unwrap_err();
        assert_eq!(e.code, "EXECUTION_FAILED");
    }
    program["types"]["credit_result"]["cases"][0]["id"] = json!("credit");
    program["types"]["credit_result"]["cases"][1]["payload"] = json!("credit_option");
    call(json!({"op":"import_program","tx":tx,"program":program}));
    let ds = call(json!({"op":"validate","tx":tx}))["diagnostics"]
        .as_array()
        .unwrap()
        .clone();
    assert!(ds.iter().any(|d| d["code"] == "ENTITY_ID"));
    assert!(ds.iter().any(|d| d["code"] == "SUM_PAYLOAD"));
}

#[test]
fn scoped_context_skips_types_used_only_inside_callees() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let call = |v: Value| execute(&store, req(v)).unwrap();
    call(json!({"op":"init"}));
    let tx = call(json!({"op":"begin_transaction"}))["tx"].clone();
    let mut p: Value = serde_json::from_str(include_str!("../examples/sums.json")).unwrap();
    p["functions"]["top"] = json!({"id":"top","module":"main","name":"top",
        "params":[],"returns":"int","body":"@read(17)"});
    call(json!({"op":"import_program","tx":tx,"program":p}));
    let rev = call(json!({"op":"commit_transaction","tx":tx}))["revision"].clone();
    let manifest: Value = serde_json::from_slice(
        &fs::read(
            dir.path()
                .join("revisions")
                .join(format!("{}.json", rev.as_str().unwrap())),
        )
        .unwrap(),
    )
    .unwrap();
    let digest = manifest["types"]["credit_result"].as_str().unwrap();
    fs::write(
        dir.path().join("entities").join(format!("{digest}.json")),
        b"broken",
    )
    .unwrap();
    let context = call(json!({"op":"get_context","id":"top"}));
    assert_eq!(context["dependencies"][0]["id"], "read");
    assert!(context.get("types").is_none());
    let needs_type = req(json!({"op":"get_context","id":"classify"}));
    assert_eq!(
        execute(&store, needs_type).unwrap_err().code,
        "STORE_CORRUPT"
    );
}
