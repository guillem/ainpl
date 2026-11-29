use super::*;
use wasm_encoder::{
    BlockType, CodeSection, ExportKind, ExportSection, Function as WasmFunction, FunctionSection,
    Instruction as W, Module, TypeSection, ValType,
};

impl Checked {
    pub fn wasm(&self) -> Vec<u8> {
        let mut types = TypeSection::new();
        let mut funcs = FunctionSection::new();
        let mut exports = ExportSection::new();
        let mut codes = CodeSection::new();
        for (i, f) in self.functions.iter().enumerate() {
            types
                .ty()
                .function(f.params.iter().map(wasm_ty), [wasm_ty(&f.returns)]);
            funcs.function(i as u32);
            exports.export(&f.id, ExportKind::Func, i as u32);
            codes.function(&compile(f, &self.layouts));
        }
        let mut module = Module::new();
        module.section(&types);
        module.section(&funcs);
        module.section(&exports);
        module.section(&codes);
        module.finish()
    }
}

fn wasm_ty(ty: &Ty) -> ValType {
    match ty {
        Ty::Int | Ty::Bool => ValType::I32,
        Ty::Named(_) => ValType::I64,
    }
}

fn compile(f: &Compiled, layouts: &Layouts) -> WasmFunction {
    let mut out = WasmFunction::new_with_locals_types(f.locals.iter().map(wasm_ty));
    // The foreign ABI represents bool as i32 and checks host values at entry.
    for (i, ty) in f.params.iter().enumerate() {
        if *ty == Ty::Bool {
            out.instruction(&W::LocalGet(i as u32));
            out.instruction(&W::I32Const(1));
            out.instruction(&W::I32GtU);
            trap_if(&mut out);
        } else if let Ty::Named(id) = ty {
            let sum = &layouts.types[id];
            let local = i as u32;
            let get_tag = |out: &mut WasmFunction| {
                out.instruction(&W::LocalGet(local));
                out.instruction(&W::I64Const(32));
                out.instruction(&W::I64ShrU);
                out.instruction(&W::I32WrapI64);
            };
            get_tag(&mut out);
            out.instruction(&W::I32Const(sum.cases.len() as i32));
            out.instruction(&W::I32GeU);
            trap_if(&mut out);
            for (tag, case) in sum.cases.iter().enumerate() {
                // Every low word is a valid integer. Bool and empty cases need a bound.
                let max = match case.payload {
                    None => 0,
                    Some(Ty::Bool) => 1,
                    _ => continue,
                };
                get_tag(&mut out);
                out.instruction(&W::I32Const(tag as i32));
                out.instruction(&W::I32Eq);
                out.instruction(&W::LocalGet(local));
                out.instruction(&W::I32WrapI64);
                out.instruction(&W::I32Const(max));
                out.instruction(&W::I32GtU);
                out.instruction(&W::I32And);
                trap_if(&mut out);
            }
        }
    }
    for inst in &f.code {
        let op = match inst {
            Inst::Const(n) => W::I32Const(*n),
            Inst::Get(i) => W::LocalGet(*i as u32),
            Inst::Set(i) => W::LocalSet(*i as u32),
            Inst::Unary(Unary::Not) => W::I32Eqz,
            Inst::Unary(Unary::Neg) => {
                out.instruction(&W::I32Const(-1));
                W::I32Mul
            }
            Inst::If(_, ty) => W::If(BlockType::Result(wasm_ty(ty))),
            Inst::Tag => {
                out.instruction(&W::I64Const(32));
                out.instruction(&W::I64ShrU);
                W::I32WrapI64
            }
            Inst::Payload => W::I32WrapI64,
            Inst::Eq64 => W::I64Eq,
            Inst::Ne64 => W::I64Ne,
            Inst::Pack(tag) => {
                out.instruction(&W::I64ExtendI32U);
                out.instruction(&W::I64Const(sums::pack(*tag, 0)));
                W::I64Or
            }
            Inst::Else(_) => W::Else,
            Inst::EndIf => W::End,
            Inst::Call(i) => W::Call(*i as u32),
            Inst::Require(_) | Inst::Ensure(_) => {
                out.instruction(&W::I32Eqz);
                trap_if(&mut out);
                continue;
            }
            Inst::Binary(op) => match op {
                Op::Add => W::I32Add,
                Op::Sub => W::I32Sub,
                Op::Mul => W::I32Mul,
                Op::Lt => W::I32LtS,
                Op::Le => W::I32LeS,
                Op::Gt => W::I32GtS,
                Op::Ge => W::I32GeS,
                Op::Eq => W::I32Eq,
                Op::Ne => W::I32Ne,
                Op::And | Op::Or => unreachable!("lowered to branches"),
            },
        };
        out.instruction(&op);
    }
    out.instruction(&W::End);
    out
}

fn trap_if(out: &mut WasmFunction) {
    out.instruction(&W::If(BlockType::Empty));
    out.instruction(&W::Unreachable);
    out.instruction(&W::End);
}
