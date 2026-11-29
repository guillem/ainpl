use ainpl::{
    model::{Case, Contract, Function, Param, Ty, Value},
    projection::{parse, render},
};

fn max_fn() -> Function {
    Function {
        id: "f_max".into(),
        module: "prices".into(),
        name: "maximum".into(),
        params: vec![
            Param {
                name: "a".into(),
                ty: Ty::Int,
            },
            Param {
                name: "b".into(),
                ty: Ty::Int,
            },
        ],
        returns: Ty::Int,
        body: "if a >= b then a else b".into(),
        contract: Contract {
            requires: vec!["a >= 0".into(), "b >= 0".into()],
            ensures: vec!["result >= a".into(), "result >= b".into()],
        },
        tests: vec![
            Case {
                name: "second wins".into(),
                args: vec![Value::Int(4), Value::Int(7)],
                expected: Value::Int(7),
            },
            Case {
                name: "tie".into(),
                args: vec![Value::Int(1), Value::Int(1)],
                expected: Value::Int(1),
            },
        ],
    }
}

#[test]
fn published_layout_is_editable_with_all_fields_and_order() {
    let original = max_fn();
    let text = "prices::maximum @f_max(a: int, b: int) -> int\n  requires a >= 0\n  requires b >= 0\n  ensures result >= a\n  ensures result >= b\n  = if a >= b then a else b\n  test \"second wins\" [4,7] => 7\n  test \"tie\" [1,1] => 1";
    assert_eq!(render(&original), text);
    assert_eq!(parse(text).unwrap(), original);
    assert_eq!(
        parse(&(text.replace('\n', "\r\n") + "\r\n")).unwrap(),
        original
    );
    let edited = text
        .replace("prices::maximum", "other::largest")
        .replace("[4,7] => 7", "[4,9] => 9");
    let f = parse(&edited).unwrap();
    assert_eq!(f.id, original.id);
    assert_eq!(f.module, "other");
    assert_eq!(f.tests[0].expected, Value::Int(9));
    assert_eq!(render(&f), edited);
}

#[test]
fn even_broken_draft_fields_and_delimiters_survive_round_trips() {
    let words = [
        "",
        "valid",
        "2x",
        " :: @(), ",
        "  =  ",
        "first\n  test \"intruder\" [] => 2",
        "   \"quote",
        "\"leading",
        "cr\r",
        "\t",
        "🚲 => [x] \u{2028}",
        "\0",
        "escaped\\n",
    ];
    for a in words {
        for b in words {
            let mut f = max_fn();
            f.module = a.into();
            f.id = b.into();
            f.name = a.into();
            f.params = vec![Param {
                name: b.into(),
                ty: Ty::Bool,
            }];
            f.body = a.into();
            f.contract = Contract {
                requires: vec![b.into(), a.into()],
                ensures: vec![a.into(), b.into()],
            };
            f.tests = vec![Case {
                name: b.into(),
                args: vec![Value::Bool(true), Value::Int(i32::MIN)],
                expected: Value::Bool(false),
            }];
            let s = render(&f);
            let p = parse(&s).unwrap_or_else(|e| panic!("{s:?} : {e:?}"));
            assert_eq!(p, f);
            assert_eq!(render(&p), s);
        }
    }
}

#[test]
fn parse_outer_format_without_requiring_a_valid_draft_expression() {
    let text = "main::empty @id() -> bool\n\n  = x +\n  test \"q \\\" ⏎\\n => [3]\" [true,-2147483648,2147483647] => false";
    let f = parse(text).unwrap();
    assert_eq!(f.body, "x +");
    assert_eq!(f.tests[0].name, "q \" ⏎\n => [3]");
    assert_eq!(
        f.tests[0].args,
        vec![
            Value::Bool(true),
            Value::Int(i32::MIN),
            Value::Int(i32::MAX)
        ]
    );
    assert_eq!(parse(&render(&f)).unwrap(), f);
}

#[test]
fn structured_errors_identify_missing_fields_bad_values_and_order() {
    let header = "main::ok @f() -> int\n";
    for (text, line, field) in [
        ("".to_string(), 1, "header"),
        ("main::ok @f(x int) -> int".into(), 1, "params"),
        ("main::ok @f() -> 123".into(), 1, "returns"),
        (format!("{header}  ensures true"), 3, "body"),
        (format!("{header}  test \"x\" [] => 42"), 2, "field"),
        (format!("{header}  = 42\n  = 17"), 3, "field"),
        (format!("{header}  = 42\n  ensures true"), 3, "field"),
        (
            format!("{header}  ensures true\n  requires true"),
            3,
            "field",
        ),
        (format!("{header}  = \"source\" extra"), 2, "body"),
        (
            format!("{header}  = 1\n  test missing [] => 1"),
            3,
            "tests.name",
        ),
        (
            format!("{header}  = 1\n  test \"a\" [1.5] => 1"),
            3,
            "tests.args",
        ),
        (
            format!("{header}  = 1\n  test \"a\" [] => 2147483648"),
            3,
            "tests.expected",
        ),
        (
            format!("{header}  = 1\n  test \"a\" [] => 1 trailing"),
            3,
            "tests.expected",
        ),
        (format!("{header}  = 1\n  body 5"), 3, "field"),
    ] {
        let error = parse(&text).unwrap_err();
        assert_eq!(error.code, "INVALID_PROJECTION", "{text}");
        let details = error.details.unwrap();
        assert_eq!(details["line"], line, "{text}");
        assert!(details["column"].as_u64().unwrap() >= 1);
        assert_eq!(details["field"], field, "{text}");
    }
}

#[test]
fn scoped_replacement_checks_identity_and_round_trips_through_commit() {
    use ainpl::{
        protocol::{Request, execute},
        store::Store,
    };
    use serde_json::{Value, json};
    let tmp = tempfile::tempdir().unwrap();
    let store = Store(tmp.path().into());
    let call = |q: Value| execute(&store, serde_json::from_value::<Request>(q).unwrap());
    call(json!({"op":"init"})).unwrap();
    let tx = call(json!({"op":"begin_transaction"})).unwrap()["tx"].clone();
    call(json!({"op":"create_function","tx":tx,"function":{
        "id":"cap","module":"main","name":"limit","params":[],"returns":"int","body":"8",
        "contract":{"ensures":["result >= 0"]},"tests":[{"name":"cap","args":[],"expected":8}]
    }}))
    .unwrap();
    let text = call(json!({"op":"project","id":"cap","tx":tx})).unwrap();
    let text = text.as_str().unwrap();
    let update =
        |source: &str| call(json!({"op":"replace_projection","id":"cap","tx":tx,"text":source}));
    assert_eq!(
        update(&text.replace("@cap", "@oops")).unwrap_err().code,
        "PROJECTION_ID"
    );
    assert_eq!(update("incomplete").unwrap_err().code, "INVALID_PROJECTION");
    assert_eq!(
        call(json!({"op":"project","id":"cap","tx":tx})).unwrap(),
        text
    );
    update(&text.replace("= 8", "= 9").replace("=> 8", "=> 9")).unwrap();
    call(json!({"op":"commit_transaction","tx":tx})).unwrap();
    assert_eq!(call(json!({"op":"run","id":"cap","args":[]})).unwrap(), 9);
}

#[test]
fn type_projection_preserves_case_order_and_incomplete_draft_strings() {
    use ainpl::{
        model::{Constructor, SumType},
        projection::{parse_type, render_type},
    };
    let decl = SumType {
        module: "main".into(),
        name: "Outcome".into(),
        id: "out".into(),
        cases: vec![
            Constructor {
                id: "unavailable".into(),
                name: "Unavailable".into(),
                payload: None,
            },
            Constructor {
                id: "bad".into(),
                name: "Bad".into(),
                payload: Some(Ty::Bool),
            },
            Constructor {
                id: "value".into(),
                name: "Value".into(),
                payload: Some(Ty::Int),
            },
        ],
    };
    let text = "type main::Outcome @out\n  Unavailable #unavailable()\n  Bad #bad(bool)\n  Value #value(int)";
    assert_eq!(render_type(&decl), text);
    assert_eq!(parse_type(&text.replace('\n', "\r\n")).unwrap(), decl);
    let mut draft = decl;
    draft.name = "has :: spaces".into();
    draft.module = "".into();
    draft.id = "\n\t \"@".into();
    draft.cases[0].id = "quoted )#".into();
    draft.cases[1].name = "False\n#ok()".into();
    draft.cases[2].payload = Some(Ty::Named("pending \" sum".into()));
    assert_eq!(parse_type(&render_type(&draft)).unwrap(), draft);
    draft.cases.clear();
    assert_eq!(parse_type(&render_type(&draft)).unwrap(), draft);
    for (invalid, field) in [
        ("Wrong @type", "header"),
        ("type main::Ty @t(int)", "header"),
        ("type main::Ty @t\n  Name #n(int, bool)", "cases.payload"),
        ("type main::Ty @t\n  Name #n(int) extra", "cases"),
        ("type main::Ty @t\n  Name #()", "cases.id"),
    ] {
        let err = parse_type(invalid).unwrap_err();
        assert_eq!(err.code, "INVALID_PROJECTION");
        assert_eq!(err.details.unwrap()["field"], field);
    }
}

fn projected_request(
    store: &ainpl::store::Store,
    q: serde_json::Value,
) -> ainpl::store::Result<serde_json::Value> {
    ainpl::protocol::execute(store, serde_json::from_value(q).unwrap())
}

fn import_for_projection(store: &ainpl::store::Store, fixture: &str) -> String {
    use serde_json::{Value, json};
    projected_request(store, json!({"op":"init"})).unwrap();
    let tx = projected_request(store, json!({"op":"begin_transaction"})).unwrap()["tx"].clone();
    let p: Value = serde_json::from_str(fixture).unwrap();
    projected_request(store, json!({"op":"import_program","tx":tx,"program":p})).unwrap();
    projected_request(store, json!({"op":"commit_transaction","tx":tx})).unwrap()["revision"]
        .as_str()
        .unwrap()
        .to_owned()
}

#[test]
fn types_appear_before_functions_and_scoped_replacement_is_transactional() {
    use ainpl::store::Store;
    use serde_json::json;
    let tmp = tempfile::tempdir().unwrap();
    let store = Store(tmp.path().into());
    let revision = import_for_projection(&store, include_str!("../examples/sums.json"));
    let call = |q| projected_request(&store, q);
    let snapshot = call(json!({"op":"export_program"})).unwrap();
    let id = "credit_option";
    let text = call(json!({"op":"project","id":id}))
        .unwrap()
        .as_str()
        .unwrap()
        .to_owned();
    assert_eq!(
        text,
        "type main::OptionalCredit @credit_option\n  Absent #absent()\n  Credit #credit(int)"
    );
    let all = call(json!({"op":"project"})).unwrap();
    let scoped = [
        "credit_option",
        "credit_result",
        "classify",
        "lookup",
        "read",
    ]
    .map(|id| {
        call(json!({"op":"project","id":id}))
            .unwrap()
            .as_str()
            .unwrap()
            .to_owned()
    });
    assert_eq!(all, scoped.join("\n\n"));

    let tx = call(json!({"op":"begin_transaction"})).unwrap()["tx"].clone();
    let update = |new: &str| call(json!({"op":"replace_projection","tx":tx,"id":id,"text":new}));
    assert_eq!(
        update(&text.replace("@credit_option", "@other"))
            .unwrap_err()
            .code,
        "PROJECTION_ID"
    );
    assert_eq!(
        update("main::x @credit_option() -> bool\n  = true")
            .unwrap_err()
            .code,
        "INVALID_PROJECTION"
    );
    assert_eq!(call(json!({"op":"project","tx":tx,"id":id})).unwrap(), text);
    update(&format!("{text}\n  Pending #pending()")).unwrap();
    assert_eq!(
        call(json!({"op":"commit_transaction","tx":tx}))
            .unwrap_err()
            .code,
        "VALIDATION_FAILED"
    );
    assert_eq!(call(json!({"op":"project","id":id})).unwrap(), text);
    assert!(
        call(json!({"op":"project","id":id,"tx":tx}))
            .unwrap()
            .as_str()
            .unwrap()
            .contains("#pending()")
    );
    let edited = "type main::Balance @credit_option\n  Coins #credit(int)\n  Empty #absent()";
    update(edited).unwrap();
    call(json!({"op":"commit_transaction","tx":tx})).unwrap();
    assert_eq!(call(json!({"op":"project","id":id})).unwrap(), edited);
    assert_eq!(
        call(json!({"op":"project","id":id,"revision":revision})).unwrap(),
        text
    );
    assert_eq!(
        call(json!({"op":"inspect_symbol","id":"credit"})).unwrap()["type"],
        id
    );
    assert_eq!(
        call(json!({"op":"export_program"})).unwrap()["functions"],
        snapshot["functions"]
    );
    assert_eq!(
        call(json!({"op":"run","id":"read","args":[17]})).unwrap(),
        17
    );
}

#[test]
fn scoped_type_and_function_projections_read_only_the_selected_blob() {
    use ainpl::store::Store;
    use serde_json::{Value, json};
    use std::fs;
    let tmp = tempfile::tempdir().unwrap();
    let store = Store(tmp.path().into());
    let revision = import_for_projection(&store, include_str!("../examples/sums.json"));
    let manifest: Value = serde_json::from_slice(
        &fs::read(
            tmp.path()
                .join("revisions")
                .join(format!("{revision}.json")),
        )
        .unwrap(),
    )
    .unwrap();
    let ruin = |d: &Value| {
        fs::write(
            tmp.path()
                .join("entities")
                .join(format!("{}.json", d.as_str().unwrap())),
            b"corrupt",
        )
        .unwrap();
    };
    let project = |id: &str| projected_request(&store, json!({"op":"project","id":id}));
    ruin(&manifest["modules"]["main"]);
    ruin(&manifest["types"]["credit_result"]);
    assert!(
        project("classify")
            .unwrap()
            .as_str()
            .unwrap()
            .contains("-> credit_result")
    );
    for digest in manifest["functions"].as_object().unwrap().values() {
        ruin(digest);
    }
    assert!(
        project("credit_option")
            .unwrap()
            .as_str()
            .unwrap()
            .contains("#credit(int)")
    );
    assert_eq!(project("credit_result").unwrap_err().code, "STORE_CORRUPT");
}

#[test]
fn primitive_only_overview_retains_the_previous_bytes() {
    use ainpl::store::Store;
    use serde_json::json;
    let tmp = tempfile::tempdir().unwrap();
    let store = Store(tmp.path().into());
    import_for_projection(&store, include_str!("../examples/discount.json"));
    let result = projected_request(&store, json!({"op":"project"})).unwrap();
    assert_eq!(
        result,
        concat!(
            "main::discount_percent @f_cap(x: int) -> int\n",
            "  ensures result >= 0 && result <= 100\n",
            "  = if x < 0 then 0 else if x > 100 then 100 else x\n",
            "  test \"negative\" [-4] => 0\n  test \"ordinary\" [35] => 35\n\n",
            "main::payable_percent @f_pay(x: int) -> int\n",
            "  = let discount = @f_cap(x) in 100 - discount"
        )
    );
}
