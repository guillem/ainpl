//! Mandatory observable-behavior proof for projects enrolled in the preferred-tier policy.
use super::{Checked, Compiled, Inst, Op, Unary, smt};
use crate::model::{Function, Program, Ty, Value};
use serde::{Deserialize, Serialize};
use serde_json::{Value as Json, json};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeSet,
    fmt::Write,
    path::Path,
    time::{Duration, Instant},
};

pub const VERIFIER_ID: &str = "ainpl.preferred-tier.checked-ir.qfbv.v1";
const MAX_STEPS: usize = 4096;
const MAX_NESTING: usize = 32;
const MAX_SLOTS: usize = 128;
const TIMEOUT_MS: u64 = 5000;
const ZERO: &str = "#x00000000";
const ONE: &str = "#x00000001";
const BV: &str = "(_ BitVec 32)";

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TierPolicy {
    pub format: u32,
    pub policy: String,
    pub standard: String,
    pub preferred: String,
    pub dynamic: String,
    pub relay: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub preferred_cap: Option<u8>,
}

type Proof<T> = Result<T, Json>;

fn inconclusive(reason: &str) -> Json {
    json!({"status":"unverified","reason":reason})
}

fn solver_error(gap: smt::Gap) -> Json {
    json!({"status":"unverified","reason":gap.reason,"detail":gap.detail})
}

#[derive(Clone)]
struct Frame {
    slots: Vec<String>,
    stack: Vec<String>,
}

struct Encoder<'a> {
    checked: &'a Checked,
    script: String,
    next_symbol: usize,
    steps: usize,
    closure: BTreeSet<String>,
    // Every activated check must succeed. A false precondition, even at root entry, is a violation.
    checks: Vec<String>,
}

impl Encoder<'_> {
    fn define(&mut self, sort: &str, body: String) -> String {
        let name = format!("v{}", self.next_symbol);
        self.next_symbol += 1;
        writeln!(self.script, "(define-fun {name} () {sort} {body})").unwrap();
        name
    }

    fn call(
        &mut self,
        index: usize,
        mut args: Vec<String>,
        path: &str,
        depth: usize,
    ) -> Proof<String> {
        let fun = &self.checked.functions[index];
        // Each reachable instruction is counted for every static call site, in both branches.
        // Straight-line code plus forward jumps means this bounds every concrete run's fuel.
        self.steps += fun.code.len();
        if self.steps > MAX_STEPS || depth > MAX_NESTING || fun.slots() > MAX_SLOTS {
            return Err(inconclusive("expansion_limit"));
        }
        if !fun.type_deps.is_empty() {
            return Err(inconclusive("unsupported_sum_types"));
        }
        self.closure.insert(fun.id.clone());
        args.resize(fun.slots(), ZERO.to_owned());
        let mut frame = Frame {
            slots: args,
            stack: Vec::new(),
        };
        self.block(fun, &mut frame, 0..fun.code.len(), path, depth)?;
        if frame.stack.len() != 1 {
            return Err(inconclusive("malformed_checked_stack"));
        }
        Ok(frame.stack.pop().unwrap())
    }

    fn block(
        &mut self,
        fun: &Compiled,
        frame: &mut Frame,
        range: std::ops::Range<usize>,
        path: &str,
        depth: usize,
    ) -> Proof<()> {
        if depth > MAX_NESTING {
            return Err(inconclusive("expansion_limit"));
        }
        let mut pc = range.start;
        while pc < range.end {
            let inst = &fun.code[pc];
            pc += 1;
            match inst {
                Inst::Const(n) => frame.stack.push(format!("#x{:08x}", *n as u32)),
                Inst::Get(slot) => frame.stack.push(frame.slots[*slot].clone()),
                Inst::Set(slot) => frame.slots[*slot] = frame.stack.pop().unwrap(),
                Inst::Unary(op) => {
                    let a = frame.stack.pop().unwrap();
                    let body = match op {
                        Unary::Not => format!("(ite (= {a} {ZERO}) {ONE} {ZERO})"),
                        Unary::Neg => format!("(bvneg {a})"),
                    };
                    frame.stack.push(self.define(BV, body));
                }
                Inst::Binary(op) => {
                    let b = frame.stack.pop().unwrap();
                    let a = frame.stack.pop().unwrap();
                    let body = match op {
                        Op::Add => format!("(bvadd {a} {b})"),
                        Op::Sub => format!("(bvsub {a} {b})"),
                        Op::Mul => format!("(bvmul {a} {b})"),
                        Op::And | Op::Or => return Err(inconclusive("unsupported_instruction")),
                        comparison => {
                            let symbol = match comparison {
                                Op::Lt => "bvslt",
                                Op::Le => "bvsle",
                                Op::Gt => "bvsgt",
                                Op::Ge => "bvsge",
                                Op::Eq => "=",
                                Op::Ne => "distinct",
                                _ => unreachable!(),
                            };
                            format!("(ite ({symbol} {a} {b}) {ONE} {ZERO})")
                        }
                    };
                    frame.stack.push(self.define(BV, body));
                }
                Inst::Require(_) | Inst::Ensure(_) => {
                    let value = frame.stack.pop().unwrap();
                    let check =
                        self.define("Bool", format!("(=> {path} (distinct {value} {ZERO}))"));
                    self.checks.push(check);
                }
                Inst::Call(index) => {
                    let count = self.checked.functions[*index].params.len();
                    let args = frame.stack.split_off(frame.stack.len() - count);
                    let result = self.call(*index, args, path, depth + 1)?;
                    frame.stack.push(result);
                }
                Inst::If(other, _) => {
                    let Inst::Else(after) = fun.code[other - 1] else {
                        return Err(inconclusive("malformed_checked_branch"));
                    };
                    let value = frame.stack.pop().unwrap();
                    let cond = self.define("Bool", format!("(distinct {value} {ZERO})"));
                    let yes = self.define("Bool", format!("(and {path} {cond})"));
                    let no = self.define("Bool", format!("(and {path} (not {cond}))"));
                    let mut alternate = frame.clone();
                    self.block(fun, frame, pc..other - 1, &yes, depth + 1)?;
                    self.block(fun, &mut alternate, *other..after - 1, &no, depth + 1)?;
                    if frame.stack.len() != alternate.stack.len() {
                        return Err(inconclusive("malformed_checked_stack"));
                    }
                    for (left, right) in frame
                        .stack
                        .iter_mut()
                        .zip(alternate.stack)
                        .chain(frame.slots.iter_mut().zip(alternate.slots))
                    {
                        if *left != right {
                            *left = self.define(BV, format!("(ite {cond} {left} {right})"));
                        }
                    }
                    pc = after;
                }
                _ => return Err(inconclusive("unsupported_instruction")),
            }
        }
        Ok(())
    }
}

#[derive(Clone, Copy)]
enum Role {
    Policy,
    Standard,
    Preferred,
    Dynamic,
    Relay,
}

impl Role {
    fn name(self) -> &'static str {
        match self {
            Self::Policy => "policy",
            Self::Standard => "standard",
            Self::Preferred => "preferred",
            Self::Dynamic => "dynamic",
            Self::Relay => "relay",
        }
    }
    fn has_flag(self) -> bool {
        matches!(self, Self::Policy | Self::Dynamic | Self::Relay)
    }
    fn expected(self, requested: i32, preferred: bool, preferred_cap: u8) -> i32 {
        let cap = if preferred {
            i32::from(preferred_cap)
        } else {
            80
        };
        let discount = requested.clamp(0, cap);
        if matches!(self, Self::Policy) {
            discount
        } else {
            100 - discount
        }
    }
}

fn root_proof(
    checked: &Checked,
    function: &Function,
    role: Role,
    preferred_cap: u8,
    solver: &Path,
    deadline: Instant,
) -> Proof<Json> {
    let mut enc = Encoder {
        checked,
        script: format!("(declare-const p0 {BV})\n"),
        next_symbol: 0,
        steps: 0,
        closure: BTreeSet::new(),
        checks: Vec::new(),
    };
    let mut args = vec!["p0".to_owned()];
    let mut symbols = args.clone();
    let tier = if role.has_flag() {
        enc.script.push_str("(declare-const p1 Bool)\n");
        symbols.push("p1".to_owned());
        args.push(enc.define(BV, format!("(ite p1 {ONE} {ZERO})")));
        "p1"
    } else if matches!(role, Role::Preferred) {
        "true"
    } else {
        "false"
    };
    let returned = enc.call(checked.ids[&function.id], args, "true", 0)?;
    let cap = enc.define(BV, format!("(ite {tier} #x{preferred_cap:08x} #x00000050)"));
    let discount = enc.define(
        BV,
        format!("(ite (bvslt p0 {ZERO}) {ZERO} (ite (bvsgt p0 {cap}) {cap} p0))"),
    );
    let expected = if matches!(role, Role::Policy) {
        discount
    } else {
        enc.define(BV, format!("(bvsub #x00000064 {discount})"))
    };
    enc.checks.push(format!("(= {returned} {expected})"));
    writeln!(enc.script, "(assert (not (and {})))", enc.checks.join(" ")).unwrap();
    let query_hash = format!("{:x}", Sha256::digest(enc.script.as_bytes()));
    let query = smt::Query {
        assertions: enc.script,
        symbols,
        solver: solver.into(),
        deadline,
    };
    let status = query.status().map_err(solver_error)?;
    let mut evidence = json!({"entity":function.id,"role":role.name(),"violation_query":status,
                              "query_sha256":query_hash,"closure":enc.closure,"instruction_bound":enc.steps});
    if status == "unsat" {
        return Ok(evidence);
    }
    let (repeat, model) = query
        .ask(&format!("(get-value ({}))", query.symbols.join(" ")))
        .map_err(solver_error)?;
    if repeat != "sat" {
        return Err(inconclusive("model_unavailable"));
    }
    let args = smt::parse_model(&model, function).map_err(solver_error)?;
    let Value::Int(request) = args[0] else {
        return Err(inconclusive("invalid_model"));
    };
    let flag = if role.has_flag() {
        args[1] == Value::Bool(true)
    } else {
        matches!(role, Role::Preferred)
    };
    let expected = role.expected(request, flag, preferred_cap);
    let observed = match checked.run(&function.id, &args) {
        Ok(value) if value == Value::Int(expected) => {
            return Err(inconclusive("witness_replay_mismatch"));
        }
        Ok(value) => json!({"returned":value}),
        Err(diag) => json!({"trap":diag}),
    };
    evidence["status"] = "disproven".into();
    evidence["reason"] = "counterexample".into();
    evidence["counterexample"] = json!({"args":args,"expected":expected,"interpreter":observed});
    Err(evidence)
}

/// Check each root for any input on which it traps or returns the wrong value.
/// Unconstrained p0 and p1 mean a candidate cannot narrow its obligations with preconditions.
pub fn verify(program: &Program, policy: &TierPolicy, z3: &Path) -> Proof<Json> {
    let roots = [
        (Role::Policy, &policy.policy),
        (Role::Standard, &policy.standard),
        (Role::Preferred, &policy.preferred),
        (Role::Dynamic, &policy.dynamic),
        (Role::Relay, &policy.relay),
    ];
    let preferred_cap = match (policy.format, policy.preferred_cap) {
        (1, None) => 90,
        (2, Some(95)) => 95,
        _ => return Err(inconclusive("invalid_policy")),
    };
    if roots
        .iter()
        .map(|(_, id)| *id)
        .collect::<BTreeSet<_>>()
        .len()
        != roots.len()
    {
        return Err(inconclusive("invalid_policy"));
    }
    let checked = crate::protocol::checked(program).map_err(
        |diags| json!({"status":"unverified","reason":"invalid_program","diagnostics":diags}),
    )?;
    let deadline = Instant::now() + Duration::from_millis(TIMEOUT_MS);
    let version = smt::solver_version(z3, deadline).map_err(solver_error)?;
    let mut reports = Vec::new();
    for (role, id) in roots {
        let f = program.functions.get(id).ok_or_else(|| {
            json!({
            "status":"unverified","reason":"missing_root","role":role.name(),"entity":id})
        })?;
        let mut params = f.params.iter().map(|p| (p.name.as_str(), &p.ty));
        if f.returns != Ty::Int
            || params.next() != Some(("requested", &Ty::Int))
            || (role.has_flag() && params.next() != Some(("preferred", &Ty::Bool)))
            || params.next().is_some()
        {
            return Err(
                json!({"status":"unverified","reason":"changed_signature","role":role.name(),"entity":id}),
            );
        }
        match root_proof(&checked, f, role, preferred_cap, z3, deadline) {
            Ok(report) => reports.push(report),
            Err(mut err) => {
                err["entity"] = json!(id);
                err["role"] = json!(role.name());
                err["verifier"] = json!(VERIFIER_ID);
                err["solver_version"] = json!(version);
                return Err(err);
            }
        }
    }
    Ok(
        json!({"status":"proven","verifier":VERIFIER_ID,"solver_version":version,"roots":reports,
              "timeout_ms":TIMEOUT_MS,"semantics":"total_observable_result"}),
    )
}
