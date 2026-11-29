use ainpl::{
    protocol::{Request, execute},
    store::{Result, Store},
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{fs, path::Path};
use tempfile::tempdir;

fn query(store: &Store, request: Value) -> Result<Value> {
    execute(store, serde_json::from_value::<Request>(request).unwrap())
}

fn call(store: &Store, request: Value) -> Value {
    query(store, request).unwrap()
}

fn commit_functions(store: &Store) -> String {
    call(store, json!({"op":"init"}));
    let tx = call(store, json!({"op":"begin_transaction"}))["tx"].clone();
    for (id, body, ensures) in [
        ("leaf", "1", vec![]),
        ("policy", "1", vec!["result >= @leaf()"]),
        ("usage", "@policy()", vec![]),
        ("unrelated", "3", vec![]),
    ] {
        let function = json!({
            "id":id,"name":id,"module":"main","params":[],"returns":"int","body":body,
            "contract":{"ensures":ensures}
        });
        call(
            store,
            json!({"op":"create_function","tx":tx,"function":function}),
        );
    }
    call(store, json!({"op":"commit_transaction","tx":tx}))["revision"]
        .as_str()
        .unwrap()
        .into()
}

fn manifest(store: &Path, revision: &str) -> Value {
    let data = fs::read(store.join("revisions").join(format!("{revision}.json"))).unwrap();
    serde_json::from_slice(&data).unwrap()
}

#[test]
fn scoped_reads_only_require_their_own_records() {
    let dir = tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let revision = commit_functions(&store);
    let snapshot = manifest(dir.path(), &revision);
    assert_eq!(snapshot["format"], 2);
    assert_eq!(
        snapshot["calls"],
        json!({
            "leaf": [], "policy": ["leaf"], "unrelated": [], "usage": ["policy"]
        })
    );
    let ruin_record = |id: &str| {
        let digest = snapshot["functions"][id].as_str().unwrap();
        fs::write(
            dir.path().join("entities").join(format!("{digest}.json")),
            b"broken",
        )
        .unwrap();
    };
    ruin_record("unrelated");
    let queries = [
        json!({"op":"inspect_symbol","id":"policy"}),
        json!({"op":"get_signature","id":"policy"}),
        json!({"op":"get_contract","id":"policy"}),
        json!({"op":"get_implementation","id":"policy"}),
        json!({"op":"project","id":"policy"}),
        json!({"op":"list_modules"}),
        json!({"op":"inspect_symbol","id":"main"}),
        json!({"op":"inspect_symbol","id":"int"}),
    ];
    for request in queries {
        call(&store, request);
    }
    let context = call(&store, json!({"op":"get_context","id":"policy"}));
    assert_eq!(context["function"]["id"], "policy");
    assert_eq!(context["dependencies"][0]["id"], "leaf");
    for op in ["export_program", "validate"] {
        assert_eq!(
            query(&store, json!({"op":op})).unwrap_err().code,
            "STORE_CORRUPT"
        );
    }
    ruin_record("policy");
    ruin_record("leaf");
    assert_eq!(
        query(&store, json!({"op":"get_context","id":"policy"}))
            .unwrap_err()
            .code,
        "STORE_CORRUPT"
    );
    assert_eq!(
        call(&store, json!({"op":"get_dependencies","id":"policy"})),
        json!(["leaf"])
    );
    for op in ["get_dependents", "get_callers"] {
        assert_eq!(
            call(&store, json!({"op":op,"id":"leaf"})),
            json!(["policy"])
        );
    }
    assert_eq!(
        call(&store, json!({"op":"get_impact","id":"leaf"}))["affected"],
        json!(["leaf", "policy", "usage"])
    );
}

#[test]
fn drafts_recompute_edges_and_legacy_revisions_remain_queryable() {
    let dir = tempdir().unwrap();
    let store = Store(dir.path().to_owned());
    let revision = commit_functions(&store);
    let mut old = manifest(dir.path(), &revision);
    old.as_object_mut().unwrap().remove("calls");
    old["format"] = json!(1);
    let mut bytes = serde_json::to_vec_pretty(&old).unwrap();
    bytes.push(b'\n');
    let legacy = format!("{:x}", Sha256::digest(&bytes));
    fs::write(
        dir.path().join("revisions").join(format!("{legacy}.json")),
        bytes,
    )
    .unwrap();

    let tx = call(&store, json!({"op":"begin_transaction"}))["tx"].clone();
    call(
        &store,
        json!({"op":"replace_implementation","id":"usage","body":"@leaf()","tx":tx}),
    );
    assert_eq!(
        call(
            &store,
            json!({"op":"get_dependencies","id":"usage","tx":tx})
        ),
        json!(["leaf"])
    );
    call(&store, json!({"op":"commit_transaction","tx":tx}));
    assert_eq!(
        call(&store, json!({"op":"get_dependencies","id":"usage"})),
        json!(["leaf"])
    );
    for id in [revision, legacy] {
        assert_eq!(
            call(
                &store,
                json!({"op":"get_dependencies","id":"usage","revision":id})
            ),
            json!(["policy"])
        );
        assert_eq!(
            call(
                &store,
                json!({"op":"get_context","id":"usage","revision":id})
            )["dependencies"][0]["id"],
            "policy"
        );
    }
}

#[test]
fn an_empty_snapshot_can_be_extended_from_a_copy_without_empty_directories() {
    let dir = tempdir().unwrap();
    let source = Store(dir.path().join("source"));
    call(&source, json!({"op":"init"}));
    let tx = call(&source, json!({"op":"begin_transaction"}))["tx"].clone();
    call(
        &source,
        json!({"op":"import_program","tx":tx,"program":{"modules":{},"functions":{}}}),
    );
    let head = call(&source, json!({"op":"commit_transaction","tx":tx}));
    let revision_file = format!("{}.json", head["revision"].as_str().unwrap());
    let copy = Store(dir.path().join("copy"));
    let revisions = copy.0.join("revisions");
    fs::create_dir_all(&revisions).unwrap();
    fs::copy(
        source.0.join("revisions").join(&revision_file),
        revisions.join(revision_file),
    )
    .unwrap();
    fs::copy(source.0.join("HEAD"), copy.0.join("HEAD")).unwrap();
    let tx = call(&copy, json!({"op":"begin_transaction"}))["tx"].clone();
    call(
        &copy,
        json!({"op":"create_module","tx":tx,"module":{"id":"core","name":"core"}}),
    );
    call(&copy, json!({"op":"commit_transaction","tx":tx}));
    assert_eq!(
        call(&copy, json!({"op":"list_modules"})),
        json!([{"id":"core","name":"core"}])
    );
}
