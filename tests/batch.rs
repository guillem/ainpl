use ainpl::{
    protocol::{Request, execute},
    store::{Error, Store},
};
use serde_json::{Value, json};

fn call(store: &Store, request: Value) -> Result<Value, Error> {
    execute(store, serde_json::from_value::<Request>(request).unwrap())
}

#[test]
fn batches_apply_in_order_and_failed_edits_leave_no_partial_state() {
    let dir = tempfile::tempdir().unwrap();
    let store = Store(dir.path().join("store"));
    call(&store, json!({"op":"init"})).unwrap();
    let tx = call(&store, json!({"op":"begin_transaction"})).unwrap()["tx"].clone();
    let create = json!({"op":"create_function","function":{"id":"f","module":"main","name":"first","params":[],"returns":"int","body":"10"}});
    let batch = |ops: Value| call(&store, json!({"op":"apply_edits","tx":tx,"edits":ops}));
    let before = || call(&store, json!({"op":"export_program","tx":tx})).unwrap();
    let original = before();
    let error =
        batch(json!([create,{"op":"rename_symbol","id":"missing","name":"new"}])).unwrap_err();
    assert_eq!(error.code, "BATCH_EDIT_FAILED");
    assert_eq!(error.details.unwrap()["index"], 1);
    assert_eq!(original, before());
    for invalid in ["commit_transaction", "begin_transaction", "validate"] {
        let error = batch(json!([create,{"op":invalid}])).unwrap_err();
        assert_eq!(error.code, "BATCH_OPERATION");
        assert_eq!(original, before());
    }
    let count=batch(json!([create,{"op":"rename_symbol","id":"f","name":"renamed"},{"op":"replace_implementation","id":"f","body":"false"}])).unwrap();
    assert_eq!(count["count"], 3);
    assert_eq!(before()["functions"]["f"]["name"], "renamed");
    assert_eq!(
        call(&store, json!({"op":"commit_transaction","tx":tx}))
            .unwrap_err()
            .code,
        "VALIDATION_FAILED"
    );
    batch(json!([{"op":"replace_implementation","id":"f","body":"42"}])).unwrap();
    call(&store, json!({"op":"commit_transaction","tx":tx})).unwrap();
    assert_eq!(
        call(&store, json!({"op":"run","id":"f","args":[]})).unwrap(),
        42
    );
}
