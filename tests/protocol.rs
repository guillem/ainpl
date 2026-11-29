use serde_json::{Value, json};
use std::{
    io::{BufRead, BufReader, Write},
    path::Path,
    process::{Child, ChildStdin, ChildStdout, Command, Stdio},
};
use tempfile::tempdir;

/// A real JSONL client. Each response must become available before the client sends the next line.
struct Session {
    process: Child,
    input: Option<ChildStdin>,
    output: BufReader<ChildStdout>,
}

impl Session {
    fn start(store: &Path) -> Self {
        let mut process = Command::new(env!("CARGO_BIN_EXE_ainpl"))
            .arg("--store")
            .arg(store)
            .arg("api")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        Self {
            input: process.stdin.take(),
            output: BufReader::new(process.stdout.take().unwrap()),
            process,
        }
    }

    fn line(&mut self, text: &str) -> Value {
        let input = self.input.as_mut().unwrap();
        writeln!(input, "{text}").unwrap();
        input.flush().unwrap();
        let mut response = String::new();
        assert!(
            self.output.read_line(&mut response).unwrap() > 0,
            "API closed after {text}"
        );
        serde_json::from_str(&response).unwrap()
    }

    fn call(&mut self, request: Value) -> Value {
        let response = self.line(&request.to_string());
        assert_eq!(response["ok"], true, "{request} → {response}");
        response["result"].clone()
    }

    fn begin(&mut self) -> Value {
        self.call(json!({"op":"begin_transaction"}))["tx"].clone()
    }

    fn commit(&mut self, tx: &Value) -> Value {
        self.call(json!({"op":"commit_transaction","tx":tx}))["revision"].clone()
    }

    fn error(&mut self, request: Value, code: &str) -> Value {
        let response = self.line(&request.to_string());
        assert_eq!(response["ok"], false, "{request} → {response}");
        assert_eq!(response["error"]["code"], code, "{response}");
        response["error"].clone()
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        drop(self.input.take());
        let _ = self.process.wait();
    }
}

#[test]
fn a_scoped_signature_change_can_be_repaired_and_published_with_its_caller() {
    let dir = tempdir().unwrap();
    let mut api = Session::start(dir.path());
    api.call(json!({"op":"init"}));
    let tx = api.begin();
    api.call(json!({"op":"create_module","tx":tx,"module":{"id":"billing","name":"billing"}}));
    let initial = json!({
        "id":"flag","name":"classify","module":"main","params":[{"name":"x","ty":"int"}],
        "returns":"int","body":"x","contract":{"requires":[],"ensures":["result == x"]},"tests":[]
    });
    api.call(json!({"op":"create_function","tx":tx,"function":initial}));
    api.call(json!({"op":"create_function","tx":tx,"function":{
        "id":"report","name":"report","module":"main","params":[],"returns":"int","body":"@flag(4) + 1",
        "tests":[{"name":"normal","args":[],"expected":5}]
    }}));
    let base = api.commit(&tx);
    let tx = api.begin();
    let params = json!([{"name":"x","ty":"bool"}]);
    api.call(json!({"op":"update_signature","tx":tx,"id":"flag","params":params,"returns":"bool"}));
    let mut expected = initial.clone();
    expected["params"] = params;
    expected["returns"] = json!("bool");
    assert_eq!(
        api.call(json!({"op":"inspect_symbol","tx":tx,"id":"flag"})),
        expected
    );
    assert_eq!(
        api.call(json!({"op":"inspect_symbol","id":"flag"})),
        initial
    );
    let diff = api.call(json!({"op":"diff_revisions","from":base,"tx":tx}));
    assert_eq!(
        diff["changes"],
        json!([{
            "id":"flag","kind":"function","change":"modified","fields":["params","returns"]
        }])
    );
    let refused = api.error(
        json!({"op":"commit_transaction","tx":tx}),
        "VALIDATION_FAILED",
    );
    let diagnostic = &refused["details"]["diagnostics"][0];
    assert_eq!(diagnostic["code"], "E_TYPE");
    assert_eq!(diagnostic["entity"], "report");
    assert_eq!(api.call(json!({"op":"head"}))["revision"], base);

    api.call(json!({"op":"replace_implementation","tx":tx,"id":"report","body":"if @flag(true) then 5 else 0"}));
    assert_eq!(
        api.call(json!({"op":"get_impact","tx":tx,"id":"flag"}))["affected"],
        json!(["flag", "report"])
    );
    let repaired = api.commit(&tx);
    let diff = api.call(json!({"op":"diff_revisions","from":base,"to":repaired}));
    assert_eq!(diff["changes"][1]["id"], "report");
    assert_eq!(diff["changes"][1]["fields"], json!(["body"]));
    assert_eq!(api.call(json!({"op":"run","id":"report","args":[]})), 5);
    assert_eq!(
        api.call(json!({"op":"run","id":"flag","revision":base,"args":[3]})),
        3
    );
    assert_eq!(
        api.call(json!({"op":"run","id":"flag","args":[false]})),
        false
    );

    let tx = api.begin();
    api.call(json!({"op":"move_symbol","id":"flag","module":"billing","tx":tx}));
    api.commit(&tx);
    let signature = api.call(json!({"op":"get_signature","id":"flag"}));
    assert_eq!(signature["module"], "billing");
    assert_eq!(signature["id"], "flag");
    assert_eq!(
        api.call(json!({"op":"get_dependencies","id":"report"})),
        json!(["flag"])
    );
    for ty in ["int", "bool"] {
        let primitive = api.call(json!({"op":"inspect_symbol","id":ty,"revision":base}));
        assert_eq!(primitive, api.call(json!({"op":"inspect_symbol","id":ty})));
        assert_eq!(primitive["id"], ty);
        assert_eq!(primitive["kind"], "primitive_type");
    }
}

#[test]
fn a_failing_stored_test_preserves_the_draft_for_repair() {
    let dir = tempdir().unwrap();
    let mut api = Session::start(dir.path());
    api.call(json!({"op":"init"}));
    let tx = api.begin();
    api.call(json!({"op":"create_function","tx":tx,"function":{
        "id":"nonzero","name":"nonzero","module":"main","params":[{"name":"x","ty":"int"}],
        "returns":"bool","body":"x > 0"
    }}));
    let base = api.commit(&tx);
    let tx = api.begin();
    let negative = json!({"name":"negative","args":[-1],"expected":true});
    api.call(json!({"op":"add_test","tx":tx,"id":"nonzero","test":negative}));
    let refused = api.error(
        json!({"op":"commit_transaction","tx":tx}),
        "VALIDATION_FAILED",
    );
    assert_eq!(refused["details"]["static"], "established");
    assert_eq!(refused["details"]["diagnostics"][0]["code"], "TEST_FAILED");
    let failed = &refused["details"]["tests"][0];
    assert_eq!(failed["actual"], false);
    assert_eq!(failed["expected"], true);
    assert_eq!(api.call(json!({"op":"head"}))["revision"], base);
    assert_eq!(
        api.call(json!({"op":"inspect_symbol","tx":tx,"id":"nonzero"}))["tests"],
        json!([negative])
    );
    assert_eq!(
        api.call(json!({"op":"inspect_symbol","id":"nonzero"}))["tests"],
        json!([])
    );
    api.call(json!({"op":"replace_implementation","tx":tx,"id":"nonzero","body":"x != 0"}));
    api.commit(&tx);
    let validation = api.call(json!({"op":"validate"}));
    assert_eq!(validation["valid"], true);
    assert_eq!(validation["tests"][0]["passed"], true);
    assert_eq!(
        api.call(json!({"op":"run","id":"nonzero","args":[0]})),
        false
    );
}

#[test]
fn jsonl_connection_survives_bad_requests_and_a_rejected_cycle() {
    let dir = tempdir().unwrap();
    let mut api = Session::start(dir.path());
    let initial = api.call(json!({"op":"init"}));
    let malformed = api.line("{");
    assert_eq!(malformed["ok"], false);
    assert_eq!(malformed["error"]["code"], "INVALID_JSON");
    api.error(
        json!({"op":"begin_transaction","typo":true}),
        "INVALID_REQUEST",
    );
    api.error(
        json!({"op":"inspect_symbol","id":"int","typo":true}),
        "INVALID_REQUEST",
    );
    assert_eq!(api.call(json!({"op":"head"})), initial);

    let tx = api.begin();
    for (id, body) in [("one", "@two()"), ("two", "@one()")] {
        api.call(json!({"op":"create_function","tx":tx,"function":{
            "id":id,"name":id,"module":"main","params":[],"returns":"int","body":body
        }}));
    }
    api.error(
        json!({"op":"commit_transaction","tx":tx,"typo":"ignored?"}),
        "INVALID_REQUEST",
    );
    let cycle = api.error(
        json!({"op":"commit_transaction","tx":tx}),
        "VALIDATION_FAILED",
    );
    let diagnostic = &cycle["details"]["diagnostics"][0];
    assert_eq!(diagnostic["code"], "E_CYCLE");
    let mut related = diagnostic["related"]
        .as_array()
        .unwrap()
        .iter()
        .map(|id| id.as_str().unwrap())
        .collect::<Vec<_>>();
    related.sort_unstable();
    assert_eq!(related, ["one", "two"]);
    api.call(json!({"op":"rollback_transaction","tx":tx}));
    assert_eq!(api.call(json!({"op":"head"})), initial);
    assert_eq!(api.call(json!({"op":"validate"}))["valid"], true);
}
