use serde_json::{Value, json};
use std::{
    fs,
    io::Write,
    path::Path,
    process::{Command, Output, Stdio},
    sync::Barrier,
    thread,
};
use tempfile::tempdir;

const BIN: &str = env!("CARGO_BIN_EXE_ainpl");

fn output_text(output: Output) -> String {
    assert!(
        output.status.success(),
        "command failed: {}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    String::from_utf8(output.stdout).unwrap()
}

fn reply(store: &Path, request: Value) -> Value {
    let mut child = Command::new(BIN)
        .arg("--store")
        .arg(store)
        .arg("api")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    writeln!(child.stdin.take().unwrap(), "{request}").unwrap();
    let text = output_text(child.wait_with_output().unwrap());
    serde_json::from_str(&text).unwrap()
}

fn call(store: &Path, request: Value) -> Value {
    let response = reply(store, request);
    assert_eq!(response["ok"], true, "{response}");
    response["result"].clone()
}

fn begin(store: &Path) -> Value {
    call(store, json!({"op": "begin_transaction"}))["tx"].clone()
}

fn seed(store: &Path, functions: &[Value]) -> Value {
    call(store, json!({"op": "init"}));
    let tx = begin(store);
    for function in functions {
        call(
            store,
            json!({"op": "create_function", "tx": tx, "function": function}),
        );
    }
    call(store, json!({"op": "commit_transaction", "tx": tx}))["revision"].clone()
}

fn build(store: &Path, path: &Path) -> Vec<u8> {
    output_text(
        Command::new(BIN)
            .arg("--store")
            .arg(store)
            .arg("build")
            .arg(path)
            .output()
            .unwrap(),
    );
    fs::read(path).unwrap()
}

#[test]
fn example_changes_a_contract_bound_policy_and_rolls_back_an_invalid_edit() {
    let store = tempdir().unwrap();
    let path = store.path();
    call(path, json!({"op": "init"}));
    let tx = begin(path);
    let program: Value = serde_json::from_str(include_str!("../examples/discount.json")).unwrap();
    call(
        path,
        json!({"op":"import_program","tx":tx,"program":program}),
    );
    call(path, json!({"op":"commit_transaction","tx":tx}));
    assert_eq!(call(path, json!({"op":"run","id":"f_pay","args":[95]})), 5);

    let output = Command::new("python3")
        .arg(concat!(env!("CARGO_MANIFEST_DIR"), "/examples/workflow.py"))
        .args(["--binary", BIN])
        .output()
        .unwrap();
    let transcript = output_text(output);
    assert!(transcript.contains("\"standalone_wasm\": 20"));
    assert!(transcript.contains("\"after_rollback\": 20"));
    assert!(transcript.contains("E_TYPE"));
}

#[test]
fn equivalent_programs_publish_identical_revisions_and_executable_bytes() {
    let tmp = tempdir().unwrap();
    let left = tmp.path().join("left");
    let right = tmp.path().join("right");
    let step = json!({
        "id":"inc", "name":"increment", "module":"main", "params":[{"name":"x","ty":"int"}],
        "returns":"int", "body":"x + 1", "contract":{"requires":["x >= 0"],"ensures":["result == x + 1"]}
    });
    let branch = json!({
        "id":"computed", "name":"computed", "module":"main", "params":[{"name":"x","ty":"int"}],
        "returns":"int", "body":"if x < 0 then x else @inc(x)"
    });
    let revision = seed(&left, &[step.clone(), branch.clone()]);
    let mut reprinted = step;
    reprinted["body"] = json!("( x+ 1 )");
    let other_revision = seed(&right, &[branch, reprinted]);
    assert_eq!(revision, other_revision);
    let a = tmp.path().join("a.wasm");
    let b = tmp.path().join("b.wasm");
    assert_eq!(build(&left, &a), build(&right, &b));

    let inputs = [i32::MIN, -4, 0, 8, i32::MAX];
    let mut interpreted = vec![];
    for x in inputs {
        let value = call(&left, json!({"op":"run","id":"computed","args":[x]}));
        assert_eq!(value, if x < 0 { x } else { x.wrapping_add(1) });
        interpreted.push(value);
    }
    let node = output_text(
        Command::new("node")
            .args([
                "-e",
                r#"
const mod = new WebAssembly.Module(require("node:fs").readFileSync(process.argv[1]));
const { exports: f } = new WebAssembly.Instance(mod);
require("node:assert/strict").throws(() => f.inc(-1), WebAssembly.RuntimeError);
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(x => f.computed(x))));
"#,
            ])
            .arg(&a)
            .arg(json!(inputs).to_string())
            .output()
            .unwrap(),
    );
    assert_eq!(
        serde_json::from_str::<Vec<Value>>(&node).unwrap(),
        interpreted
    );
    assert_eq!(
        reply(&left, json!({"op":"run","id":"inc","args":[-1]}))["ok"],
        false
    );
    let evidence = call(&left, json!({"op":"verify","id":"inc"}));
    assert_eq!(evidence["status"], "unverified");
    assert_eq!(evidence["runtime_checked"], true);
}

#[test]
fn contract_changes_have_their_own_diff_and_evidence() {
    let store = tempdir().unwrap();
    let path = store.path();
    let identity = json!({
        "id":"key", "name":"enabled", "module":"main", "params":[{"name":"b","ty":"bool"}],
        "returns":"bool", "body":"b", "contract":{"ensures":["result == b"]}
    });
    let caller = json!({
        "id":"user", "name":"user", "module":"main", "params":[{"name":"b","ty":"bool"}],
        "returns":"bool", "body":"@key(b)"
    });
    let base = seed(path, &[identity, caller]);
    let evidence = call(path, json!({"op":"verify","id":"key"}));
    assert_eq!(evidence["status"], "proven");
    assert_eq!(evidence["inputs_examined"], 2);
    let tx = begin(path);
    call(
        path,
        json!({"op":"update_contract","tx":tx,"id":"key","contract":{"ensures":["result"]}}),
    );
    let diff = call(path, json!({"op":"diff_revisions","from":base,"tx":tx}));
    assert_eq!(diff["changes"][0]["fields"], json!(["contract"]));
    let invalid = call(path, json!({"op":"verify","tx":tx,"id":"key"}));
    assert_eq!(invalid["status"], "disproven");
    assert_eq!(invalid["counterexample"]["args"], json!([false]));
    assert_eq!(
        reply(path, json!({"op":"commit_transaction","tx":tx}))["ok"],
        false
    );
    call(path, json!({"op":"rollback_transaction","tx":tx}));

    let rename = begin(path);
    call(
        path,
        json!({"op":"rename_symbol","tx":rename,"id":"key","name":"eligible"}),
    );
    let renamed = call(path, json!({"op":"commit_transaction","tx":rename}))["revision"].clone();
    let diff = call(
        path,
        json!({"op":"diff_revisions","from":base,"to":renamed}),
    );
    assert_eq!(diff["changes"].as_array().unwrap().len(), 1);
    assert_eq!(diff["changes"][0]["id"], "key");
    assert_eq!(diff["changes"][0]["fields"], json!(["name"]));
    assert_eq!(
        call(path, json!({"op":"get_callers","id":"key"})),
        json!(["user"])
    );
    assert_eq!(
        call(path, json!({"op":"get_dependencies","id":"user"})),
        json!(["key"])
    );
    assert_eq!(
        call(path, json!({"op":"get_impact","id":"key"}))["affected"],
        json!(["key", "user"])
    );
    assert_eq!(
        call(path, json!({"op":"run","id":"user","args":[false]})),
        false
    );
}

#[test]
fn competing_processes_publish_exactly_one_draft() {
    let store = tempdir().unwrap();
    let path = store.path();
    let function = json!({"id":"answer","name":"answer","module":"main","params":[],"returns":"int","body":"0"});
    seed(path, &[function]);
    let txs = [begin(path), begin(path)];
    for (i, tx) in txs.iter().enumerate() {
        call(
            path,
            json!({"op":"replace_implementation","tx":tx,"id":"answer","body":(i+1).to_string()}),
        );
    }
    let gate = Barrier::new(2);
    let responses = thread::scope(|scope| {
        let gate = &gate;
        let workers = txs.each_ref().map(|tx| {
            scope.spawn(move || {
                gate.wait();
                reply(path, json!({"op":"commit_transaction","tx":tx}))
            })
        });
        workers.map(|worker| worker.join().unwrap())
    });
    assert_eq!(responses.iter().filter(|r| r["ok"] == true).count(), 1);
    let winner = responses.iter().position(|r| r["ok"] == true).unwrap();
    let loser = 1 - winner;
    assert_eq!(responses[loser]["error"]["code"], "TX_CONFLICT");
    assert_eq!(
        call(path, json!({"op":"run","id":"answer","args":[]})),
        json!(winner + 1)
    );
    assert_eq!(
        call(
            path,
            json!({"op":"run","id":"answer","args":[],"tx":txs[loser]})
        ),
        json!(loser + 1)
    );
    call(path, json!({"op":"rollback_transaction","tx":txs[loser]}));
}
