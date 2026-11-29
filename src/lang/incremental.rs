//! Reuse checked functions only when their source and resolved call operands still match.
use super::*;

pub(crate) fn check(
    program: &Program,
    previous: Option<(&Program, &Checked)>,
) -> Result<(Checked, usize), Vec<Diagnostic>> {
    let ids: BTreeMap<_, _> = program
        .functions
        .keys()
        .cloned()
        .enumerate()
        .map(|(index, id)| (id, index))
        .collect();
    let mut functions = Vec::with_capacity(ids.len());
    let mut diagnostics = Vec::new();
    let mut reused = 0;
    for (id, function) in &program.functions {
        let cached = previous.and_then(|(old, checked)| {
            if old.functions.get(id) != Some(function) {
                return None;
            }
            let compiled = &checked.functions[checked.ids[id]];
            // Call instructions contain a numeric target. Insertions and removals can
            // shift that number even when the callee's logical ID and signature survive.
            let compatible = compiled.deps.iter().all(|dep| {
                ids.get(dep) == checked.ids.get(dep)
                    && program.functions.get(dep).is_some_and(|new| {
                        let prior = &old.functions[dep];
                        new.returns == prior.returns && new.params == prior.params
                    })
            });
            compatible.then(|| Arc::clone(compiled))
        });
        if let Some(compiled) = cached {
            functions.push(compiled);
            reused += 1;
        } else {
            match Lower::function(program, &ids, function) {
                Ok(compiled) => functions.push(Arc::new(compiled)),
                Err(d) => diagnostics.push(*d),
            }
        }
    }
    if !diagnostics.is_empty() {
        return Err(diagnostics);
    }
    let checked = Checked { functions, ids };
    checked.check_acyclic()?;
    Ok((checked, reused))
}
