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
        ("main::ok @f() -> boolean".into(), 1, "returns"),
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
