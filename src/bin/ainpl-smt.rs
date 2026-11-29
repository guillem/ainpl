use ainpl::lang::smt;
use ainpl::model::Program;
use serde_json::{Value as Json, json};
use std::{env, fs::File, io, path::PathBuf, process::ExitCode};

const HELP: &str = "ainpl-smt [--z3 PATH] [--timeout-ms 1..60000] SNAPSHOT.json FUNCTION_ID\nUse '-' as SNAPSHOT.json to read an exported program from stdin.";

fn main() -> ExitCode {
    let mut args = env::args().skip(1).peekable();
    if matches!(args.peek().map(String::as_str), Some("-h" | "--help")) {
        println!("{HELP}");
        return ExitCode::SUCCESS;
    }
    match run(args) {
        Ok(report) => {
            let exit = match report["status"].as_str() {
                Some("proven") => 0,
                Some("disproven") => 1,
                _ => 2,
            };
            println!("{report}");
            ExitCode::from(exit)
        }
        Err(error) => {
            eprintln!("{}", json!({"status":"error","error":error}));
            ExitCode::from(2)
        }
    }
}

fn run(mut args: impl Iterator<Item = String>) -> Result<Json, Json> {
    let mut z3 = PathBuf::from("z3");
    let mut timeout = 5000;
    let mut positionals = vec![];
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--z3" => z3 = args.next().ok_or_else(|| json!(HELP))?.into(),
            "--timeout-ms" => {
                timeout = args
                    .next()
                    .and_then(|s| s.parse::<u64>().ok())
                    .ok_or_else(|| json!(HELP))?
            }
            _ if arg.starts_with("--") => return Err(json!(HELP)),
            _ => positionals.push(arg),
        }
    }
    let [path, id] = positionals.as_slice() else {
        return Err(json!(HELP));
    };
    let program: Program = if path == "-" {
        serde_json::from_reader(io::stdin().lock())
    } else {
        serde_json::from_reader(File::open(path).map_err(|e| json!(e.to_string()))?)
    }
    .map_err(|e| json!(e.to_string()))?;
    smt::verify(&program, id, &z3, timeout)
        .map_err(|diagnostics| json!({"diagnostics":diagnostics}))
}
