//! Optional SMT-LIB verification of call-free contracts over signed i32 and Bool.
use super::{Checked, Expr, Kind, Op, Unary, syntax};
use crate::model::{Diagnostic, Function, Program, Ty, Value};
use serde_json::{Value as Json, json};
use std::{
    fmt::Write as _,
    fs::File,
    io::{Read, Seek, Write},
    path::Path,
    process::{Command, Stdio},
    time::{Duration, Instant},
};
use tempfile::NamedTempFile;

const MAX_TIMEOUT_MS: u64 = 60_000;
const MAX_OUTPUT: u64 = 2 * 1024 * 1024;

pub fn verify(
    program: &Program,
    id: &str,
    z3: &Path,
    timeout_ms: u64,
) -> Result<Json, Vec<Diagnostic>> {
    if !(1..=MAX_TIMEOUT_MS).contains(&timeout_ms) {
        return Err(vec![Diagnostic::new(
            "SMT_ARGUMENT",
            id,
            "timeout_ms",
            "expected an integer from 1 through 60000 milliseconds",
        )]);
    }
    let checked = crate::protocol::checked(program)?;
    let f = program.functions.get(id).ok_or_else(|| {
        vec![Diagnostic::new(
            "E_ENTITY",
            id,
            "verify",
            "unknown function",
        )]
    })?;
    let mut report =
        json!({"method":"z3_qf_bv","entity":id,"status":"unverified","timeout_ms":timeout_ms});
    if f.contract.requires.is_empty() && f.contract.ensures.is_empty() {
        report["status"] = "no_contract".into();
        return Ok(report);
    }
    if !checked.type_dependencies(id).is_empty() {
        report["reason"] = "unsupported_sum_types".into();
        return Ok(report);
    }
    if !checked.dependencies(id).is_empty() {
        report["reason"] = "unsupported_calls".into();
        return Ok(report);
    }
    let deadline = Instant::now() + Duration::from_millis(timeout_ms);
    if let Err(gap) = solve(&checked, f, z3, deadline, &mut report) {
        report["reason"] = gap.reason.into();
        report["detail"] = gap.detail.into();
    }
    Ok(report)
}

pub(super) struct Gap {
    pub(super) reason: &'static str,
    pub(super) detail: String,
}

impl Gap {
    fn new(reason: &'static str, detail: impl Into<String>) -> Self {
        Self {
            reason,
            detail: detail.into(),
        }
    }
}

impl From<std::io::Error> for Gap {
    fn from(e: std::io::Error) -> Self {
        Self::new("io_error", e.to_string())
    }
}

type Outcome<T> = Result<T, Gap>;

struct Encoder {
    bindings: Vec<(String, String)>,
    local: usize,
}

impl Encoder {
    fn field(&mut self, source: &str) -> Outcome<String> {
        let expr = syntax::parse(source).map_err(|e| Gap::new("encoding_error", e.message))?;
        self.term(&expr)
    }

    fn term(&mut self, e: &Expr) -> Outcome<String> {
        Ok(match &e.kind {
            Kind::Int(x) => format!("#x{:08x}", *x as u32),
            Kind::Bool(b) => b.to_string(),
            Kind::Var(name) => self
                .bindings
                .iter()
                .rev()
                .find(|(n, _)| n == name)
                .map(|(_, symbol)| symbol.clone())
                .ok_or_else(|| Gap::new("encoding_error", "unbound variable"))?,
            Kind::Unary(op, x) => format!(
                "({} {})",
                match op {
                    Unary::Neg => "bvneg",
                    Unary::Not => "not",
                },
                self.term(x)?
            ),
            Kind::Binary(op, x, y) => {
                let symbol = match op {
                    Op::Or => "or",
                    Op::And => "and",
                    Op::Eq => "=",
                    Op::Ne => "distinct",
                    Op::Lt => "bvslt",
                    Op::Le => "bvsle",
                    Op::Gt => "bvsgt",
                    Op::Ge => "bvsge",
                    Op::Add => "bvadd",
                    Op::Sub => "bvsub",
                    Op::Mul => "bvmul",
                };
                format!("({symbol} {} {})", self.term(x)?, self.term(y)?)
            }
            Kind::If(c, x, y) => format!(
                "(ite {} {} {})",
                self.term(c)?,
                self.term(x)?,
                self.term(y)?
            ),
            Kind::Let(name, x, y) => {
                let value = self.term(x)?;
                let local = format!("l{}", self.local);
                self.local += 1;
                self.bindings.push((name.clone(), local.clone()));
                let body = self.term(y)?;
                self.bindings.pop();
                format!("(let (({local} {value})) {body})")
            }
            Kind::Construct(..) | Kind::Match(..) => {
                return Err(Gap::new(
                    "unsupported_sum_types",
                    "sum types require another encoding",
                ));
            }
            Kind::Call(..) => {
                return Err(Gap::new(
                    "unsupported_calls",
                    "call-free expressions required",
                ));
            }
        })
    }
}

fn sort(ty: &Ty) -> Outcome<&'static str> {
    match ty {
        Ty::Int => Ok("(_ BitVec 32)"),
        Ty::Bool => Ok("Bool"),
        Ty::Named(_) => Err(Gap::new(
            "unsupported_sum_types",
            "sum types require another encoding",
        )),
    }
}

pub(super) struct Query {
    pub(super) assertions: String,
    pub(super) symbols: Vec<String>,
    pub(super) solver: std::path::PathBuf,
    pub(super) deadline: Instant,
}

impl Query {
    pub(super) fn ask(&self, suffix: &str) -> Outcome<(String, String)> {
        let ms = remaining(self.deadline)?.as_millis().max(1);
        let mut script = NamedTempFile::new()?;
        writeln!(
            script,
            "(set-logic QF_BV)\n(set-option :produce-models true)\n(set-option :timeout {ms})"
        )?;
        writeln!(script, "{}\n(check-sat)\n{suffix}", self.assertions)?;
        let mut command = Command::new(&self.solver);
        command.arg("-smt2").arg(script.path());
        let output = run_limited(command, self.deadline, "solver_unavailable")?;
        let (first, tail) = output
            .trim()
            .split_once('\n')
            .unwrap_or((output.trim(), ""));
        match first.trim() {
            "sat" | "unsat" => Ok((first.trim().into(), tail.trim().into())),
            "unknown" => Err(Gap::new(
                "solver_unknown",
                if tail.is_empty() {
                    "Z3 returned unknown"
                } else {
                    tail.trim()
                },
            )),
            _ => Err(Gap::new("solver_output", output)),
        }
    }

    pub(super) fn status(&self) -> Outcome<String> {
        // A reason is also available when Z3's internal timeout fires before our wall deadline.
        let (status, tail) = self.ask("(get-info :reason-unknown)")?;
        if tail.lines().count() != 1
            || !tail.starts_with("(:reason-unknown ")
            || !tail.ends_with(')')
        {
            return Err(Gap::new(
                "solver_output",
                format!("unexpected status response: {tail}"),
            ));
        }
        Ok(status)
    }
}

fn solve(
    c: &Checked,
    f: &Function,
    z3: &Path,
    deadline: Instant,
    report: &mut Json,
) -> Outcome<()> {
    report["solver_version"] = solver_version(z3, deadline)?.into();
    let mut enc = Encoder {
        bindings: vec![],
        local: 0,
    };
    let mut query = Query {
        assertions: String::new(),
        symbols: vec![],
        solver: z3.into(),
        deadline,
    };
    for (i, p) in f.params.iter().enumerate() {
        let symbol = format!("p{i}");
        writeln!(
            query.assertions,
            "(declare-const {symbol} {})",
            sort(&p.ty)?
        )
        .unwrap();
        enc.bindings.push((p.name.clone(), symbol.clone()));
        query.symbols.push(symbol);
    }
    for clause in &f.contract.requires {
        writeln!(query.assertions, "(assert {})", enc.field(clause)?).unwrap();
    }
    let entry = query.status()?;
    report["entry_query"] = entry.clone().into();
    if entry == "unsat" {
        report["status"] = "proven".into();
        report["vacuous"] = true.into();
        return Ok(());
    }
    let body = enc.field(&f.body)?;
    writeln!(
        query.assertions,
        "(define-fun r () {} {body})",
        sort(&f.returns)?
    )
    .unwrap();
    enc.bindings.push(("result".into(), "r".into()));
    let clauses = f
        .contract
        .ensures
        .iter()
        .map(|x| enc.field(x))
        .collect::<Outcome<Vec<_>>>()?;
    let conjunction = match clauses.as_slice() {
        [] => "true".into(),
        [one] => one.clone(),
        _ => format!("(and {})", clauses.join(" ")),
    };
    writeln!(query.assertions, "(assert (not {conjunction}))").unwrap();
    let violation = query.status()?;
    report["violation_query"] = violation.clone().into();
    if violation == "unsat" {
        report["status"] = "proven".into();
        report["vacuous"] = false.into();
        return Ok(());
    }
    let args = if query.symbols.is_empty() {
        vec![]
    } else {
        let (status, model) = query.ask(&format!("(get-value ({}))", query.symbols.join(" ")))?;
        if status != "sat" {
            return Err(Gap::new(
                "model_unavailable",
                "repeated violation query did not return sat",
            ));
        }
        parse_model(&model, f)?
    };
    report["candidate_args"] = json!(args);
    let diagnostic = match c.run(&f.id, &args) {
        Err(d) if d.entity == f.id && d.code == "E_ENSURES" => d,
        _ => {
            return Err(Gap::new(
                "replay_mismatch",
                "interpreter did not reproduce a failed postcondition",
            ));
        }
    };
    replay_wasm(c, &f.id, &args, deadline)?;
    report.as_object_mut().unwrap().remove("candidate_args");
    report["counterexample"] = json!({
        "args":args, "diagnostic":diagnostic,
        "replay":{"interpreter":"postcondition_failed","wasm":"trapped"}
    });
    report["status"] = "disproven".into();
    Ok(())
}

pub(super) fn solver_version(path: &Path, deadline: Instant) -> Outcome<String> {
    let mut command = Command::new(path);
    command.arg("-version");
    Ok(run_limited(command, deadline, "solver_unavailable")?
        .trim()
        .into())
}

fn remaining(deadline: Instant) -> Outcome<Duration> {
    deadline
        .checked_duration_since(Instant::now())
        .filter(|d| !d.is_zero())
        .ok_or_else(|| Gap::new("timeout", "verification deadline expired"))
}

fn run_limited(mut command: Command, deadline: Instant, missing: &'static str) -> Outcome<String> {
    remaining(deadline)?;
    // Files avoid a full stdout or stderr pipe blocking the child while we enforce the deadline.
    let mut output = tempfile::tempfile()?;
    let mut errors = tempfile::tempfile()?;
    let mut child = command
        .stdin(Stdio::null())
        .stdout(output.try_clone()?)
        .stderr(errors.try_clone()?)
        .spawn()
        .map_err(|e| Gap::new(missing, e.to_string()))?;
    let status = loop {
        if let Some(status) = child.try_wait()? {
            break status;
        }
        match remaining(deadline) {
            Ok(left) => std::thread::sleep(left.min(Duration::from_millis(2))),
            Err(timeout) => {
                let _ = child.kill();
                child.wait()?;
                return Err(timeout);
            }
        }
    };
    remaining(deadline)?;
    let read = |stream: &mut File| -> Outcome<String> {
        if stream.metadata()?.len() > MAX_OUTPUT {
            return Err(Gap::new(
                "output_limit",
                "subprocess output exceeds two MiB",
            ));
        }
        stream.rewind()?;
        let mut result = String::new();
        stream.read_to_string(&mut result)?;
        Ok(result)
    };
    let text = read(&mut output)?;
    if !status.success() {
        return Err(Gap::new(
            "subprocess_error",
            format!("{status}: {} {text}", read(&mut errors)?),
        ));
    }
    Ok(text)
}

pub(super) fn parse_model(source: &str, f: &Function) -> Outcome<Vec<Value>> {
    // Z3's default get-value printer uses #x plus eight hex digits for a 32-bit vector.
    let invalid = || {
        Gap::new(
            "invalid_model",
            "expected one named Bool or 32-bit hex value per parameter",
        )
    };
    let tokenized = source.replace('(', " ( ").replace(')', " ) ");
    let mut tokens = tokenized.split_whitespace();
    if tokens.next() != Some("(") {
        return Err(invalid());
    }
    let mut args = vec![];
    for (i, p) in f.params.iter().enumerate() {
        if tokens.next() != Some("(") || tokens.next() != Some(&format!("p{i}")) {
            return Err(invalid());
        }
        let value = tokens.next().ok_or_else(invalid)?;
        args.push(match (&p.ty, value) {
            (Ty::Bool, "true") => Value::Bool(true),
            (Ty::Bool, "false") => Value::Bool(false),
            (Ty::Int, hex)
                if hex.starts_with("#x")
                    && hex.len() == 10
                    && hex[2..].bytes().all(|b| b.is_ascii_hexdigit()) =>
            {
                Value::Int(u32::from_str_radix(&hex[2..], 16).map_err(|_| invalid())? as i32)
            }
            _ => return Err(invalid()),
        });
        if tokens.next() != Some(")") {
            return Err(invalid());
        }
    }
    if tokens.next() != Some(")") || tokens.next().is_some() {
        return Err(invalid());
    }
    Ok(args)
}

fn replay_wasm(c: &Checked, id: &str, args: &[Value], deadline: Instant) -> Outcome<()> {
    let mut wasm = NamedTempFile::new()?;
    wasm.write_all(&c.wasm())?;
    let script = r#"
        const fs = require("node:fs");
        const instance = new WebAssembly.Instance(new WebAssembly.Module(fs.readFileSync(process.argv[1])));
        const run = instance.exports[process.argv[2]], args = JSON.parse(process.argv[3]).map(Number);
        try { run(...args); console.log("returned"); }
        catch (error) { if (!(error instanceof WebAssembly.RuntimeError)) throw error; console.log("trapped"); }
    "#;
    let mut command = Command::new("node");
    command
        .arg("-e")
        .arg(script)
        .arg("--")
        .arg(wasm.path())
        .arg(id)
        .arg(json!(args).to_string());
    if run_limited(command, deadline, "wasm_runtime_unavailable")?.trim() != "trapped" {
        return Err(Gap::new(
            "replay_mismatch",
            "Wasm execution did not reproduce a trap",
        ));
    }
    Ok(())
}
