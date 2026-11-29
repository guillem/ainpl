//! Elaboration into a checked, typed stack program shared by both execution backends.
mod execute;
pub(crate) mod incremental;
pub mod protected;
pub mod smt;
mod sums;
mod syntax;
use sums::Layouts;
mod verify;
mod wasm;

use crate::model::{Diagnostic, Function, Program, Ty, Value};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
};
use syntax::{Expr, Kind, Op, Unary};

pub fn canonical_expression(source: &str) -> Result<String, String> {
    let expr = syntax::parse(source).map_err(|e| format!("byte {}: {}", e.offset, e.message))?;
    let canonical = expr.render(0);
    if canonical != source {
        // Added spaces or grouping parentheses can cross a source-size or nesting limit.
        syntax::parse(&canonical)
            .map_err(|e| format!("canonical expression at byte {}: {}", e.offset, e.message))?;
    }
    Ok(canonical)
}

pub struct Checked {
    layouts: Layouts,
    functions: Vec<Arc<Compiled>>,
    ids: BTreeMap<String, usize>,
}

struct Compiled {
    id: String,
    params: Vec<Ty>,
    returns: Ty,
    locals: Vec<Ty>,
    type_deps: BTreeSet<String>,
    code: Vec<Inst>,
    deps: BTreeSet<String>,
    has_contract: bool,
    cases: Vec<Vec<Value>>,
}

#[derive(Clone, Debug)]
enum Inst {
    Const(i32),
    Get(usize),
    Set(usize),
    Unary(Unary),
    Binary(Op),
    If(usize, Ty),
    Pack(u32),
    Tag,
    Payload,
    Eq64,
    Ne64,
    Else(usize),
    EndIf,
    Call(usize),
    Require(usize),
    Ensure(usize),
}

pub fn check(program: &Program) -> Result<Checked, Vec<Diagnostic>> {
    incremental::check(program, None).map(|(checked, _)| checked)
}

impl Compiled {
    fn slots(&self) -> usize {
        self.params.len() + self.locals.len()
    }
}

impl Checked {
    pub fn type_dependencies(&self, id: &str) -> BTreeSet<String> {
        self.ids
            .get(id)
            .map(|i| self.functions[*i].type_deps.clone())
            .unwrap_or_default()
    }

    pub fn dependencies(&self, id: &str) -> BTreeSet<String> {
        self.ids
            .get(id)
            .map(|i| self.functions[*i].deps.clone())
            .unwrap_or_default()
    }

    fn check_acyclic(&self) -> Result<(), Vec<Diagnostic>> {
        // Kahn's algorithm avoids host-stack growth on long chains of tiny definitions.
        let mut pending: Vec<_> = self.functions.iter().map(|f| f.deps.len()).collect();
        let mut users = vec![vec![]; pending.len()];
        for (i, f) in self.functions.iter().enumerate() {
            for dep in &f.deps {
                users[self.ids[dep]].push(i);
            }
        }
        let mut ready: Vec<_> = (0..pending.len()).filter(|i| pending[*i] == 0).collect();
        while let Some(i) = ready.pop() {
            for j in &users[i] {
                pending[*j] -= 1;
                if pending[*j] == 0 {
                    ready.push(*j);
                }
            }
        }
        if let Some(mut i) = pending.iter().position(|count| *count != 0) {
            // A blocked caller might only lead to a cycle. Walk until the cycle itself repeats.
            let mut seen = BTreeMap::new();
            let mut path = Vec::new();
            loop {
                if let Some(start) = seen.insert(i, path.len()) {
                    let mut d = Diagnostic::new(
                        "E_CYCLE",
                        &self.functions[i].id,
                        "calls",
                        "recursive call cycle",
                    );
                    d.related = path[start..].to_vec();
                    d.suggestion = Some("Remove a call edge from this cycle.".into());
                    return Err(vec![d]);
                }
                path.push(self.functions[i].id.clone());
                i = self.functions[i]
                    .deps
                    .iter()
                    .map(|id| self.ids[id])
                    .find(|j| pending[*j] != 0)
                    .expect("remaining edge");
            }
        }
        Ok(())
    }
}

type Issue = Box<Diagnostic>;
type Check<T> = Result<T, Issue>;

struct Lower<'a> {
    program: &'a Program,
    layouts: &'a Layouts,
    ids: &'a BTreeMap<String, usize>,
    output: Compiled,
    bindings: Vec<(String, Ty, usize)>,
    location: String,
}

impl<'a> Lower<'a> {
    fn function(
        program: &'a Program,
        layouts: &'a Layouts,
        ids: &'a BTreeMap<String, usize>,
        f: &Function,
    ) -> Check<Compiled> {
        let mut this = Self {
            program,
            layouts,
            ids,
            bindings: vec![],
            location: String::new(),
            output: Compiled {
                id: f.id.clone(),
                params: f.params.iter().map(|p| p.ty.clone()).collect(),
                returns: f.returns.clone(),
                locals: vec![],
                type_deps: BTreeSet::new(),
                code: vec![],
                deps: BTreeSet::new(),
                has_contract: !f.contract.requires.is_empty() || !f.contract.ensures.is_empty(),
                cases: f.tests.iter().map(|t| t.args.clone()).collect(),
            },
        };
        for ty in f
            .params
            .iter()
            .map(|p| &p.ty)
            .chain(std::iter::once(&f.returns))
        {
            if let Ty::Named(id) = ty {
                if !layouts.types.contains_key(id) {
                    return Err(Box::new(Diagnostic::new(
                        "E_TYPE_ID",
                        &f.id,
                        "signature",
                        format!("unknown type '{id}'"),
                    )));
                }
                this.output.type_deps.insert(id.clone());
            }
        }
        for (i, p) in f.params.iter().enumerate() {
            if !syntax::binding(&p.name) || this.bindings.iter().any(|(name, _, _)| name == &p.name)
            {
                return Err(Box::new(Diagnostic::new(
                    "E_PARAM",
                    &f.id,
                    &format!("params[{i}]"),
                    "parameter needs a unique, non-reserved identifier",
                )));
            }
            this.bindings.push((p.name.clone(), p.ty.clone(), i));
        }
        for (i, source) in f.contract.requires.iter().enumerate() {
            this.field(format!("contract.requires[{i}]"), source, Ty::Bool)?;
            this.emit(Inst::Require(i));
        }
        this.field("body".into(), &f.body, f.returns.clone())?;
        if !f.contract.ensures.is_empty() {
            let result = this.bind("result", f.returns.clone());
            this.emit(Inst::Set(result));
            for (i, source) in f.contract.ensures.iter().enumerate() {
                this.field(format!("contract.ensures[{i}]"), source, Ty::Bool)?;
                this.emit(Inst::Ensure(i));
            }
            this.emit(Inst::Get(result));
        }
        Ok(this.output)
    }

    fn field(&mut self, field: String, source: &str, expected: Ty) -> Check<()> {
        self.location = field;
        let expr = syntax::parse(source).map_err(|e| self.issue("E_PARSE", e.offset, e.message))?;
        self.expect(&expr, expected)
    }

    fn issue(&self, code: &str, offset: usize, message: impl Into<String>) -> Issue {
        Box::new(Diagnostic::new(
            code,
            &self.output.id,
            &format!("{}@{offset}", self.location),
            message,
        ))
    }

    fn expect(&mut self, expr: &Expr, expected: Ty) -> Check<()> {
        let actual = self.lower(expr)?;
        if actual != expected {
            let mut d = self.issue(
                "E_TYPE",
                expr.offset,
                format!("expected {}, found {}", expected.id(), actual.id()),
            );
            d.expected = Some(expected.id().into());
            d.actual = Some(actual.id().into());
            return Err(d);
        }
        Ok(())
    }

    fn local(&mut self, ty: Ty) -> usize {
        let slot = self.output.slots();
        self.output.locals.push(ty);
        slot
    }

    fn bind(&mut self, name: &str, ty: Ty) -> usize {
        let slot = self.local(ty.clone());
        self.bindings.push((name.to_owned(), ty, slot));
        slot
    }

    fn emit(&mut self, inst: Inst) -> usize {
        let position = self.output.code.len();
        self.output.code.push(inst);
        position
    }

    fn lower(&mut self, expr: &Expr) -> Check<Ty> {
        Ok(match &expr.kind {
            Kind::Int(n) => {
                self.emit(Inst::Const(*n));
                Ty::Int
            }
            Kind::Bool(b) => {
                self.emit(Inst::Const(i32::from(*b)));
                Ty::Bool
            }
            Kind::Construct(id, args) => self.construct(id, args, expr.offset)?,
            Kind::Match(value, arms) => self.match_value(value, arms)?,

            Kind::Var(name) => {
                let (_, ty, slot) = self
                    .bindings
                    .iter()
                    .rev()
                    .find(|(n, _, _)| n == name)
                    .ok_or_else(|| {
                        self.issue("E_NAME", expr.offset, format!("unbound variable '{name}'"))
                    })?;
                let ty = ty.clone();
                self.emit(Inst::Get(*slot));
                ty
            }
            Kind::Let(name, init, body) => {
                let ty = self.lower(init)?;
                let slot = self.bind(name, ty);
                self.emit(Inst::Set(slot));
                let returns = self.lower(body)?;
                self.bindings.pop();
                returns
            }
            Kind::If(c, a, b) => {
                self.expect(c, Ty::Bool)?;
                let branch = self.emit(Inst::If(0, Ty::Bool));
                let returns = self.lower(a)?;
                let other = self.emit(Inst::Else(0));
                self.expect(b, returns.clone())?;
                self.finish_if(branch, other, &returns);
                returns
            }
            Kind::Unary(op, a) => {
                let ty = match op {
                    Unary::Neg => Ty::Int,
                    Unary::Not => Ty::Bool,
                };
                self.expect(a, ty.clone())?;
                self.emit(Inst::Unary(*op));
                ty
            }
            Kind::Binary(op, a, b) => self.binary(*op, a, b)?,
            Kind::Call(id, args) => {
                let target = self.program.functions.get(id).ok_or_else(|| {
                    let mut d =
                        self.issue("E_CALLEE", expr.offset, format!("missing function '{id}'"));
                    d.related.push(id.clone());
                    d
                })?;
                if target.params.len() != args.len() {
                    let mut d = self.issue(
                        "E_ARITY",
                        expr.offset,
                        format!("wrong argument count for '{id}'"),
                    );
                    d.expected = Some(target.params.len().to_string());
                    d.actual = Some(args.len().to_string());
                    d.related.push(id.clone());
                    return Err(d);
                }
                for (arg, param) in args.iter().zip(&target.params) {
                    self.expect(arg, param.ty.clone())?;
                }
                self.output.deps.insert(id.clone());
                self.emit(Inst::Call(self.ids[id]));
                for ty in target
                    .params
                    .iter()
                    .map(|p| &p.ty)
                    .chain(std::iter::once(&target.returns))
                {
                    if let Ty::Named(id) = ty {
                        self.output.type_deps.insert(id.clone());
                    }
                }
                target.returns.clone()
            }
        })
    }

    fn finish_if(&mut self, branch: usize, other: usize, ty: &Ty) {
        let end = self.emit(Inst::EndIf);
        self.output.code[branch] = Inst::If(other + 1, ty.clone());
        self.output.code[other] = Inst::Else(end + 1);
    }

    fn binary(&mut self, op: Op, left: &Expr, right: &Expr) -> Check<Ty> {
        match op {
            Op::Or | Op::And => {
                self.expect(left, Ty::Bool)?;
                let branch = self.emit(Inst::If(0, Ty::Bool));
                if op == Op::Or {
                    self.emit(Inst::Const(1));
                } else {
                    self.expect(right, Ty::Bool)?;
                }
                let other = self.emit(Inst::Else(0));
                if op == Op::And {
                    self.emit(Inst::Const(0));
                } else {
                    self.expect(right, Ty::Bool)?;
                }
                self.finish_if(branch, other, &Ty::Bool);
                Ok(Ty::Bool)
            }
            Op::Eq | Op::Ne => {
                let ty = self.lower(left)?;
                let wide = matches!(&ty, Ty::Named(_));
                self.expect(right, ty)?;
                self.emit(if wide {
                    if op == Op::Eq { Inst::Eq64 } else { Inst::Ne64 }
                } else {
                    Inst::Binary(op)
                });
                Ok(Ty::Bool)
            }
            _ => {
                self.expect(left, Ty::Int)?;
                self.expect(right, Ty::Int)?;
                self.emit(Inst::Binary(op));
                Ok(if matches!(op, Op::Add | Op::Sub | Op::Mul) {
                    Ty::Int
                } else {
                    Ty::Bool
                })
            }
        }
    }
}

#[cfg(test)]
mod tests;
