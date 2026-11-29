use ainpl::{
    protocol::{Request, Session, execute},
    store::Store,
};
use serde_json::{Value, json};

fn request(value: Value) -> Request {
    serde_json::from_value(value).unwrap()
}

fn compare(store: &Store, session: &mut Session, tx: &Value) -> (Value, Value) {
    let mut warm = session
        .execute(
            store,
            request(json!({"op":"validate","tx":tx,"profile":true})),
        )
        .unwrap();
    let work = warm
        .as_object_mut()
        .unwrap()
        .remove("work")
        .unwrap_or(Value::Null);
    let fresh = execute(store, request(json!({"op":"validate","tx":tx}))).unwrap();
    assert_eq!(warm, fresh);
    (warm, work)
}

#[test]
fn cached_diagnostics_and_evidence_match_fresh_validation_across_edits() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().into());
    let call = |op| execute(&store, request(op)).unwrap();
    call(json!({"op":"init"}));
    let tx = call(json!({"op":"begin_transaction"}))["tx"].clone();
    let mut p = call(json!({"op":"export_program","tx":tx}));
    for (id, body) in [
        ("leaf", "1"),
        ("caller", "@leaf()"),
        ("outer", "@caller()"),
        ("other", "42"),
    ] {
        p["functions"][id] =
            json!({"id":id,"module":"main","name":id,"params":[],"returns":"int","body":body});
    }
    p["functions"]["outer"]["contract"] = json!({"ensures":["result == 1"]});
    p["functions"]["outer"]["tests"] = json!([{"name":"through two calls","args":[],"expected":1}]);
    let mut session = Session::default();
    let import = |p: &Value| {
        call(json!({"op":"import_program","tx":tx,"program":p}));
    };
    import(&p);
    let (r, counts) = compare(&store, &mut session, &tx);
    assert_eq!(r["valid"], true);
    assert_eq!(counts["elaboration_reused"], 0);
    assert_eq!(compare(&store, &mut session, &tx).1["evidence_reused"], 4);

    p["functions"]["leaf"]["body"] = json!("2");
    import(&p);
    let (r, counts) = compare(&store, &mut session, &tx);
    assert_eq!(counts["elaboration_reused"], 3);
    assert_eq!(counts["evidence_reused"], 1);
    assert_eq!(r["verification"]["outer"]["status"], "disproven");
    assert_eq!(r["tests"][0]["passed"], false);

    p["functions"]["leaf"]["body"] = json!("1");
    p["functions"]["leaf"]["contract"] = json!({"requires":["false"]});
    import(&p);
    let (r, counts) = compare(&store, &mut session, &tx);
    assert_eq!(r["valid"], false);
    assert_eq!(counts["evidence_reused"], 1);

    p["functions"]["leaf"]["contract"] = json!({});
    p["functions"]["leaf"]["params"] = json!([{"name":"x","ty":"int"}]);
    import(&p);
    let (r, _) = compare(&store, &mut session, &tx);
    assert_eq!(r["diagnostics"][0]["code"], "E_ARITY");
    p["functions"]["caller"]["body"] = json!("@leaf(22)");
    import(&p);
    assert_eq!(compare(&store, &mut session, &tx).0["valid"], true);

    // Inserting a lower-sorting ID shifts the numeric indices of all call targets.
    p["functions"]["aaa"] = p["functions"]["other"].clone();
    p["functions"]["aaa"]["name"] = json!("aaa");
    p["functions"]["aaa"]["id"] = json!("aaa");
    import(&p);
    let (r, counts) = compare(&store, &mut session, &tx);
    assert_eq!(r["valid"], true);
    assert_eq!(counts["elaboration_reused"], 2);
    assert_eq!(counts["evidence_reused"], 4);
    p["modules"]["main"]["name"] = json!("new_main");
    import(&p);
    assert_eq!(
        compare(&store, &mut session, &tx).1["elaboration_reused"],
        5
    );

    // Exercise new call-only cycles, deletion and changes to contract-only dependencies.
    p["functions"]["leaf"]["body"] = json!("@outer()");
    import(&p);
    assert_eq!(
        compare(&store, &mut session, &tx).0["diagnostics"][0]["code"],
        "E_CYCLE"
    );
    p["functions"]["leaf"]["body"] = json!("1");
    p["functions"]["other"]["contract"] = json!({"ensures":["result == @outer()"]});
    import(&p);
    assert_eq!(
        compare(&store, &mut session, &tx).0["verification"]["other"]["status"],
        "disproven"
    );
    p["functions"].as_object_mut().unwrap().remove("caller");
    import(&p);
    assert_eq!(compare(&store, &mut session, &tx).0["valid"], false);
}
