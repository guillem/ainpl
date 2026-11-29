use super::*;
use crate::model::SumType;
use syntax::Arm;

pub(super) struct Layouts {
    pub types: BTreeMap<String, SumType>,
    cases: BTreeMap<String, (String, u32)>,
}

impl Layouts {
    pub fn new(program: &Program) -> Result<Self, Vec<Diagnostic>> {
        let mut cases = BTreeMap::new();
        for (id, sum) in &program.types {
            if id != &sum.id || sum.cases.is_empty() || sum.cases.len() > u32::MAX as usize {
                return Err(vec![Diagnostic::new(
                    "E_SUM_DECL",
                    id,
                    "cases",
                    "sum type needs a matching ID and at least one constructor",
                )]);
            }
            for (tag, case) in sum.cases.iter().enumerate() {
                if matches!(&case.payload, Some(Ty::Named(_)))
                    || cases
                        .insert(case.id.clone(), (id.clone(), tag as u32))
                        .is_some()
                {
                    return Err(vec![Diagnostic::new(
                        "E_SUM_DECL",
                        id,
                        &format!("cases[{tag}]"),
                        "constructor IDs must be unique and payloads must be primitive",
                    )]);
                }
            }
        }
        Ok(Self {
            types: program.types.clone(),
            cases,
        })
    }

    pub fn encode(&self, value: &Value, ty: &Ty) -> Option<i64> {
        match (value, ty) {
            (Value::Int(x), Ty::Int) => Some(i64::from(*x)),
            (Value::Bool(b), Ty::Bool) => Some(i64::from(*b)),
            (Value::Variant { case, payload }, Ty::Named(id)) => {
                let (owner, tag) = self.cases.get(case)?;
                if owner != id {
                    return None;
                }
                let case = &self.types[id].cases[*tag as usize];
                let low = match (&case.payload, payload) {
                    (None, None) => 0,
                    (Some(t), Some(v)) => self.encode(v, t)? as u32,
                    _ => return None,
                };
                Some(pack(*tag, low))
            }
            _ => None,
        }
    }

    pub fn decode(&self, bits: i64, ty: &Ty) -> Value {
        match ty {
            Ty::Int => Value::Int(bits as i32),
            Ty::Bool => Value::Bool(bits != 0),
            Ty::Named(id) => {
                let case = &self.types[id].cases[(bits as u64 >> 32) as usize];
                Value::Variant {
                    case: case.id.clone(),
                    payload: case
                        .payload
                        .as_ref()
                        .map(|t| Box::new(self.decode(i64::from(bits as i32), t))),
                }
            }
        }
    }
}

pub(super) fn pack(tag: u32, low: u32) -> i64 {
    ((u64::from(tag) << 32) | u64::from(low)) as i64
}

impl Lower<'_> {
    pub(super) fn construct(&mut self, id: &str, args: &[Expr], at: usize) -> Check<Ty> {
        let (owner, tag) = self.layouts.cases.get(id).ok_or_else(|| {
            self.issue("E_CONSTRUCTOR", at, format!("unknown constructor '{id}'"))
        })?;
        let sig = &self.layouts.types[owner].cases[*tag as usize];
        match (&sig.payload, args) {
            (None, []) => {
                self.emit(Inst::Const(0));
            }
            (Some(ty), [arg]) => self.expect(arg, ty.clone())?,
            _ => {
                return Err(self.issue(
                    "E_CONSTRUCTOR_ARITY",
                    at,
                    format!(
                        "constructor '{id}' expects {} argument(s)",
                        usize::from(sig.payload.is_some())
                    ),
                ));
            }
        }
        self.emit(Inst::Pack(*tag));
        self.output.type_deps.insert(owner.clone());
        Ok(Ty::Named(owner.clone()))
    }

    pub(super) fn match_value(&mut self, value: &Expr, arms: &[Arm]) -> Check<Ty> {
        let matched = self.lower(value)?;
        let Ty::Named(id) = &matched else {
            return Err(self.issue("E_MATCH_TYPE", value.offset, "match needs a sum value"));
        };
        let sum = &self.layouts.types[id];
        let slot = self.local(matched.clone());
        self.output.type_deps.insert(id.clone());
        self.emit(Inst::Set(slot));
        let mut seen = BTreeSet::new();
        let mut branches = vec![];
        let mut returns = None;
        for (i, arm) in arms.iter().enumerate() {
            let Some((owner, tag)) = self.layouts.cases.get(&arm.case) else {
                return Err(self.issue(
                    "E_CONSTRUCTOR",
                    arm.offset,
                    format!("unknown constructor '{}'", arm.case),
                ));
            };
            if owner != id {
                return Err(self.issue(
                    "E_MATCH_CASE",
                    arm.offset,
                    format!(
                        "constructor '{}' belongs to '{owner}', expected '{id}'",
                        arm.case
                    ),
                ));
            }
            if !seen.insert(&arm.case) {
                return Err(self.issue(
                    "E_MATCH_DUPLICATE",
                    arm.offset,
                    format!("duplicate match arm '{}'", arm.case),
                ));
            }
            let payload = &sum.cases[*tag as usize].payload;
            if payload.is_some() != arm.binding.is_some() {
                return Err(self.issue(
                    "E_PATTERN_ARITY",
                    arm.offset,
                    format!(
                        "pattern '{}' requires {} binding(s)",
                        arm.case,
                        usize::from(payload.is_some())
                    ),
                ));
            }
            let branch = if i + 1 < arms.len() {
                self.emit(Inst::Get(slot));
                self.emit(Inst::Tag);
                self.emit(Inst::Const(*tag as i32));
                self.emit(Inst::Binary(Op::Eq));
                Some(self.emit(Inst::If(0, Ty::Bool)))
            } else {
                None
            };
            if let (Some(name), Some(ty)) = (&arm.binding, payload) {
                self.emit(Inst::Get(slot));
                self.emit(Inst::Payload);
                let local = self.bind(name, ty.clone());
                self.emit(Inst::Set(local));
            }
            if let Some(ty) = &returns {
                self.expect(&arm.body, Ty::clone(ty))?;
            } else {
                returns = Some(self.lower(&arm.body)?);
            }
            if arm.binding.is_some() {
                self.bindings.pop();
            }
            if let Some(branch) = branch {
                let other = self.emit(Inst::Else(0));
                branches.push((branch, other));
            }
        }
        let missing: Vec<_> = sum
            .cases
            .iter()
            .filter(|c| !seen.contains(&c.id))
            .map(|c| c.id.clone())
            .collect();
        if !missing.is_empty() {
            let mut d = self.issue(
                "E_MATCH_MISSING",
                value.offset,
                format!("missing match arms: {}", missing.join(", ")),
            );
            d.related = missing;
            return Err(d);
        }
        // Layout validation guarantees a nonempty constructor set.
        let result = returns.expect("nonempty exhaustive match");
        for (branch, other) in branches.into_iter().rev() {
            self.finish_if(branch, other, &result);
        }
        Ok(result)
    }
}
