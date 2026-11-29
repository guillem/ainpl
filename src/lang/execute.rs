use super::*;

impl Checked {
    /// Interpreter fuel bounds very large acyclic call trees in interactive requests.
    pub fn run(&self, id: &str, args: &[Value]) -> Result<Value, Box<Diagnostic>> {
        let index = *self
            .ids
            .get(id)
            .ok_or_else(|| Box::new(Diagnostic::new("E_ENTITY", id, "run", "unknown function")))?;
        let target = &self.functions[index];
        if args.len() != target.params.len() {
            let mut d = Diagnostic::new("E_ARITY", id, "args", "wrong argument count");
            d.expected = Some(target.params.len().to_string());
            d.actual = Some(args.len().to_string());
            return Err(Box::new(d));
        }
        let mut slots = Vec::with_capacity(target.slots());
        for (i, (arg, expected)) in args.iter().zip(&target.params).enumerate() {
            let bits = self.layouts.encode(arg, expected).ok_or_else(|| {
                let mut d = Diagnostic::new(
                    "E_TYPE",
                    id,
                    &format!("args[{i}]"),
                    "wrong argument type or constructor payload",
                );
                d.expected = Some(expected.id().into());
                d.actual = Some(match arg {
                    Value::Int(_) => "int".into(),
                    Value::Bool(_) => "bool".into(),
                    Value::Variant { .. } => serde_json::json!(arg).to_string(),
                });
                Box::new(d)
            })?;
            slots.push(bits);
        }
        slots.resize(target.slots(), 0);
        let mut stack = Vec::<i64>::new();
        let mut frames = vec![Frame {
            function: index,
            pc: 0,
            base: 0,
        }];
        let mut fuel = 1_000_000_u32;
        while let Some(frame) = frames.last_mut() {
            let f = &self.functions[frame.function];
            let Some(inst) = f.code.get(frame.pc) else {
                slots.truncate(frame.base);
                frames.pop();
                continue;
            };
            if fuel == 0 {
                return Err(Box::new(Diagnostic::new(
                    "E_FUEL",
                    &f.id,
                    "run",
                    "evaluation exceeded the interpreter's instruction budget",
                )));
            }
            fuel -= 1;
            frame.pc += 1;
            match inst {
                Inst::Const(n) => stack.push(i64::from(*n)),
                Inst::Pack(tag) => {
                    let payload = stack.pop().unwrap();
                    stack.push(sums::pack(*tag, payload as u32));
                }
                Inst::Tag => {
                    let value = stack.pop().unwrap();
                    stack.push(i64::from((value as u64 >> 32) as i32));
                }
                Inst::Payload => {
                    let value = stack.pop().unwrap();
                    stack.push(i64::from(value as i32));
                }
                Inst::Eq64 | Inst::Ne64 => {
                    let right = stack.pop().unwrap();
                    let left = stack.pop().unwrap();
                    stack.push(i64::from((left == right) == matches!(inst, Inst::Eq64)));
                }
                Inst::Get(slot) => stack.push(slots[frame.base + slot]),
                Inst::Set(slot) => slots[frame.base + slot] = stack.pop().unwrap(),
                Inst::Unary(op) => {
                    let a = stack.pop().unwrap() as i32;
                    stack.push(i64::from(match op {
                        Unary::Not => i32::from(a == 0),
                        Unary::Neg => a.wrapping_neg(),
                    }));
                }
                Inst::Binary(op) => {
                    let b = stack.pop().unwrap() as i32;
                    let a = stack.pop().unwrap() as i32;
                    stack.push(i64::from(match op {
                        Op::Add => a.wrapping_add(b),
                        Op::Sub => a.wrapping_sub(b),
                        Op::Mul => a.wrapping_mul(b),
                        Op::Lt => i32::from(a < b),
                        Op::Le => i32::from(a <= b),
                        Op::Gt => i32::from(a > b),
                        Op::Ge => i32::from(a >= b),
                        Op::Eq => i32::from(a == b),
                        Op::Ne => i32::from(a != b),
                        Op::And | Op::Or => unreachable!("lowered to branches"),
                    }));
                }
                Inst::If(other, _) => {
                    if stack.pop().unwrap() == 0 {
                        frame.pc = *other;
                    }
                }
                Inst::Else(end) => frame.pc = *end,
                Inst::EndIf => (),
                Inst::Call(callee) => {
                    let callee_fn = &self.functions[*callee];
                    let base = slots.len();
                    let first = stack.len() - callee_fn.params.len();
                    slots.extend_from_slice(&stack[first..]);
                    stack.truncate(first);
                    slots.resize(base + callee_fn.slots(), 0);
                    frames.push(Frame {
                        function: *callee,
                        pc: 0,
                        base,
                    });
                }
                Inst::Require(i) | Inst::Ensure(i) => {
                    if stack.pop().unwrap() == 0 {
                        let (code, field) = if matches!(inst, Inst::Require(_)) {
                            ("E_REQUIRES", "requires")
                        } else {
                            ("E_ENSURES", "ensures")
                        };
                        return Err(Box::new(Diagnostic::new(
                            code,
                            &f.id,
                            &format!("contract.{field}[{i}]"),
                            "contract clause evaluated to false",
                        )));
                    }
                }
            }
        }
        let result = stack.pop().expect("checked function returns a value");
        Ok(self.layouts.decode(result, &target.returns))
    }
}

struct Frame {
    function: usize,
    pc: usize,
    base: usize,
}
