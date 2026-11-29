use ainpl::{
    protocol::{Op, Request, Session, execute},
    store::{Error, Result, Store},
};
use serde_json::{Value, json};
use std::{
    env,
    io::{self, BufRead, Write},
    path::{Path, PathBuf},
    process::ExitCode,
};
use tempfile::NamedTempFile;

const HELP: &str = "\
ainpl [--store DIRECTORY] [--compact] COMMAND

  init                 Initialize a store (default ./program.ain)
  import FILE.json     Commit a complete program snapshot to an initialized store
  protect-tier POLICY.json /absolute/path/to/z3 [AUTHORITY.json]
                       Enroll the current revision and optionally designate an approver
  get_protection       Inspect trusted policy and evidence at HEAD
  api                  Serve JSON Lines on stdin and stdout
  project [ID]         Print a deterministic human-readable projection
  show ID              Inspect a semantic entity
  run ID [ARG ...]     Interpret with JSON integer, Boolean or sum arguments
  verify ID            Check a function's contract and report evidence
  build FILE.wasm      Compile the committed program to standalone Wasm
  OP [JSON_OBJECT]     Call any native operation, e.g. begin_transaction

Use --compact for single-line JSON. See docs/interface.md for operations.";

fn request(value: Value) -> Result<Request> {
    serde_json::from_value(value).map_err(|e| Error::new("INVALID_REQUEST", e.to_string()))
}

fn envelope(result: Result<Value>) -> Value {
    match result {
        Ok(v) => json!({"ok":true,"result":v}),
        Err(e) => json!({"ok":false,"error":e}),
    }
}

fn serve(store: &Store) -> Result<()> {
    let mut out = io::stdout().lock();
    let mut session = Session::default();
    for line in io::stdin().lock().lines() {
        let line = line?;
        let result = serde_json::from_str::<Request>(&line)
            .map_err(|e| {
                let code = if e.is_data() {
                    "INVALID_REQUEST"
                } else {
                    "INVALID_JSON"
                };
                Error::new(code, e.to_string())
            })
            .and_then(|r| session.execute(store, r));
        writeln!(out, "{}", envelope(result))?;
        out.flush()?;
    }
    Ok(())
}

fn write_wasm(store: &Store, dest: &Path) -> Result<Value> {
    if dest.extension().and_then(|s| s.to_str()) != Some("wasm") {
        return Err(Error::new(
            "CLI_ARGUMENTS",
            "Choose an output file ending in .wasm",
        ));
    }
    let r = store.head()?;
    let p = store.load(&r)?;
    let bytes = ainpl::protocol::compile(&p)?;
    let dir = dest
        .parent()
        .filter(|d| !d.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let mut tmp = NamedTempFile::new_in(dir)?;
    tmp.write_all(&bytes)?;
    tmp.as_file().sync_all()?;
    tmp.persist(dest).map_err(|e| e.error)?;
    Ok(json!({"file":dest,"bytes":bytes.len(),"revision":r}))
}

fn import_file(store: &Store, path: &Path) -> Result<Value> {
    let program = serde_json::from_reader(std::fs::File::open(path)?)?;
    let begin = execute(store, request(json!({"op":"begin_transaction"}))?)?;
    let tx = begin["tx"]
        .as_str()
        .expect("begin returns a transaction ID");
    let draft_op = |op| Request {
        op,
        tx: Some(tx.to_owned()),
        revision: None,
    };
    let result = execute(store, draft_op(Op::ImportProgram { program }))
        .and_then(|_| execute(store, draft_op(Op::CommitTransaction {})));
    result.map_err(|mut e| {
        let details = e.details.get_or_insert_with(|| json!({}));
        details["tx"] = json!(tx);
        e
    })
}

fn cli() -> Result<bool> {
    let mut args = env::args().skip(1).peekable();
    let mut store = Store(PathBuf::from("program.ain"));
    let mut compact = false;
    while let Some(arg) = args.peek() {
        match arg.as_str() {
            "--store" => {
                args.next();
                store.0 = args
                    .next()
                    .ok_or_else(|| Error::new("CLI_ARGUMENTS", "--store needs a directory"))?
                    .into();
            }
            "--compact" => {
                args.next();
                compact = true;
            }
            _ => break,
        }
    }
    let command = args.next().unwrap_or_else(|| "help".into());
    let args: Vec<_> = args.collect();
    let usage = || Error::new("CLI_ARGUMENTS", HELP);
    let result = match (command.as_str(), args.as_slice()) {
        ("--help" | "-h" | "help", []) => {
            println!("{HELP}");
            return Ok(true);
        }
        ("api", []) => {
            serve(&store)?;
            return Ok(true);
        }
        ("protect-tier", [policy, solver]) => {
            let policy = serde_json::from_reader(std::fs::File::open(policy)?)?;
            store.protect_tier(policy, Path::new(solver))
        }
        ("protect-tier", [policy, solver, authority]) => {
            let policy = serde_json::from_reader(std::fs::File::open(policy)?)?;
            let authority = serde_json::from_reader(std::fs::File::open(authority)?)?;
            store.enroll_tier(policy, Path::new(solver), Some(authority))
        }
        ("import", [file]) => import_file(&store, Path::new(file)),
        ("build", [out]) => write_wasm(&store, Path::new(out)),
        ("run", [id, values @ ..]) if !id.trim_start().starts_with('{') => {
            let args = values
                .iter()
                .map(|v| serde_json::from_str(v))
                .collect::<std::result::Result<_, _>>()?;
            execute(
                &store,
                Request {
                    op: Op::Run {
                        id: id.clone(),
                        args,
                    },
                    revision: None,
                    tx: None,
                },
            )
        }
        ("show", [id]) => execute(&store, request(json!({"op":"inspect_symbol","id":id}))?),
        ("verify", [id]) if !id.trim_start().starts_with('{') => {
            execute(&store, request(json!({"op":"verify","id":id}))?)
        }
        ("project", [] | [_])
            if !args
                .first()
                .is_some_and(|s| s.trim_start().starts_with('{')) =>
        {
            execute(&store, request(json!({"op":"project","id":args.first()}))?)
        }
        (_, [] | [_]) => {
            let mut v: Value = match args.first() {
                Some(s) => serde_json::from_str(s)?,
                None => json!({}),
            };
            let fields = v.as_object_mut().ok_or_else(usage)?;
            if fields.insert("op".into(), json!(command)).is_some() {
                return Err(usage());
            }
            execute(&store, request(v)?)
        }
        _ => return Err(usage()),
    };
    let ok = result.is_ok();
    if command == "project"
        && !compact
        && let Ok(Value::String(s)) = &result
    {
        println!("{s}");
    } else if compact {
        println!("{}", envelope(result));
    } else {
        println!("{}", serde_json::to_string_pretty(&envelope(result))?);
    }
    Ok(ok)
}

fn main() -> ExitCode {
    match cli() {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::FAILURE,
        Err(e) => {
            eprintln!("{}", envelope(Err(e)));
            ExitCode::FAILURE
        }
    }
}
