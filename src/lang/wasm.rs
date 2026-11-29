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
            types.ty().function(
                std::iter::repeat_n(ValType::I32, f.params.len()),
                [ValType::I32],
            );
            funcs.function(i as u32);
            exports.export(&f.id, ExportKind::Func, i as u32);
            codes.function(&compile(f));
        }
        let mut module = Module::new();
        module.section(&types);
        module.section(&funcs);
        module.section(&exports);
        module.section(&codes);
        module.finish()
    }
}

fn compile(f: &Compiled) -> WasmFunction {
    let count = (f.slots - f.params.len()) as u32;
    let locals = (count > 0).then_some((count, ValType::I32));
    let mut out = WasmFunction::new(locals);
    // The foreign ABI represents bool as i32 and checks host values at entry.
    for (i, ty) in f.params.iter().enumerate() {
        if *ty == Ty::Bool {
            out.instruction(&W::LocalGet(i as u32));
            out.instruction(&W::I32Const(1));
            out.instruction(&W::I32GtU);
            trap_if(&mut out);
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
            Inst::If(_) => W::If(BlockType::Result(ValType::I32)),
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
