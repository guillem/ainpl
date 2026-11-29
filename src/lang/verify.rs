use super::*;
use serde_json::{Value as Json, json};

impl Checked {
    /// Reports evidence for the conjunction of a function's contract obligations.
    pub fn verify(&self, id: &str) -> Json {
        let Some(index) = self.ids.get(id) else {
            return json!({"status":"unverified","method":"unknown_function","runtime_checked":false});
        };
        let f = &self.functions[*index];
        if !f.has_contract {
            return json!({"status":"no_contract","method":"none","runtime_checked":false,"inputs_examined":0,"inputs_admitted":0});
        }

        let exhaustive =
            f.deps.is_empty() && f.params.len() <= 8 && f.params.iter().all(|p| *p == Ty::Bool);
        let inputs = if exhaustive {
            (0..1_usize << f.params.len())
                .map(|mask| {
                    (0..f.params.len())
                        .map(|i| Value::Bool((mask >> i) & 1 == 1))
                        .collect()
                })
                .collect()
        } else {
            samples(f, &self.layouts)
        };
        let method = if exhaustive {
            "exhaustive_boolean_domain"
        } else {
            "sampled_inputs"
        };
        let mut report = json!({
            "status":"unverified","method":method,"runtime_checked":true,"inputs_examined":0,"inputs_completed":0
        });
        let mut admitted = 0;
        for (i, args) in inputs.iter().enumerate() {
            report["inputs_examined"] = (i + 1).into();
            match self.run(id, args) {
                Ok(_) => {
                    admitted += 1;
                    report["inputs_completed"] = admitted.into();
                }
                Err(d) if d.code == "E_REQUIRES" && d.entity == id => (),
                Err(d) if d.code == "E_ENSURES" || d.code == "E_REQUIRES" => {
                    report["status"] = "disproven".into();
                    report["counterexample"] = json!({"args":args, "diagnostic":d});
                    return report;
                }
                Err(d) => {
                    report["incomplete"] = json!(d);
                    return report;
                }
            }
        }
        report["inputs_admitted"] = admitted.into();
        if exhaustive {
            report["status"] = "proven".into();
            report["vacuous"] = (admitted == 0).into();
        }
        report
    }
}

fn samples(f: &Compiled, layouts: &Layouts) -> Vec<Vec<Value>> {
    let mut inputs: Vec<_> = f
        .cases
        .iter()
        .filter(|args| {
            args.len() == f.params.len()
                && args
                    .iter()
                    .zip(&f.params)
                    .all(|(v, ty)| layouts.encode(v, ty).is_some())
        })
        .cloned()
        .collect();
    let numbers = [0, 1, -1, i32::MIN, i32::MAX];
    for shift in 0..numbers.len() {
        for mixed in [false, true] {
            let args = f
                .params
                .iter()
                .enumerate()
                .map(|(i, ty)| {
                    let index = if mixed {
                        (shift + i) % numbers.len()
                    } else {
                        shift
                    };
                    match ty {
                        Ty::Int => Value::Int(numbers[index]),
                        Ty::Bool => Value::Bool(index % 2 == 1),
                        Ty::Named(id) => {
                            let cases = &layouts.types[id].cases;
                            let tag = index % cases.len();
                            let low = match &cases[tag].payload {
                                None => 0,
                                Some(Ty::Bool) => (index % 2) as u32,
                                _ => numbers[index] as u32,
                            };
                            layouts.decode(sums::pack(tag as u32, low), ty)
                        }
                    }
                })
                .collect();
            if !inputs.contains(&args) {
                inputs.push(args);
            }
        }
    }
    inputs
}
