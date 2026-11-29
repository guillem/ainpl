//! Deterministic lexical symbol retrieval over public names, IDs and enclosing declarations.
use crate::model::Program;
use serde_json::{Value, json};
use std::collections::BTreeSet;

fn word(text: &str) -> String {
    let mut normalized = text.to_ascii_lowercase();
    let n = normalized.len();
    if n > 4 && normalized.ends_with("ies") {
        normalized.truncate(n - 3);
        normalized.push('y');
    } else if ["ches", "shes", "sses", "xes", "zes"]
        .iter()
        .any(|ending| normalized.ends_with(ending))
    {
        normalized.truncate(n - 2);
    } else if n > 3
        && normalized.ends_with('s')
        && !["ss", "us", "is"]
            .iter()
            .any(|ending| normalized.ends_with(ending))
    {
        normalized.pop();
    }
    normalized
}

fn terms(text: &str) -> BTreeSet<String> {
    let mut terms = BTreeSet::new();
    for chunk in text
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
    {
        let bytes = chunk.as_bytes();
        let mut start = 0;
        for i in 1..bytes.len() {
            // Examples: readFile -> read/File, HTTPServer -> HTTP/Server.
            if bytes[i].is_ascii_uppercase()
                && (!bytes[i - 1].is_ascii_uppercase()
                    || bytes.get(i + 1).is_some_and(u8::is_ascii_lowercase))
            {
                terms.insert(word(&chunk[start..i]));
                start = i;
            }
        }
        terms.insert(word(&chunk[start..]));
    }
    terms
}

struct Symbol<'a> {
    id: &'a str,
    name: &'a str,
    kind: &'static str,
    module: Option<&'a str>,
    owner: Option<&'a str>,
}

/// Search one program snapshot. Module filters use stable module IDs.
pub fn find(program: &Program, query: &str, module: Option<&str>, limit: usize) -> Vec<Value> {
    let query = query.trim();
    let requested = terms(query);
    if requested.is_empty() || limit == 0 {
        return Vec::new();
    }

    let mut symbols = Vec::new();
    if module.is_none() {
        for id in ["bool", "int"] {
            symbols.push(Symbol {
                id,
                name: id,
                kind: "primitive_type",
                module: None,
                owner: None,
            });
        }
        for m in program.modules.values() {
            symbols.push(Symbol {
                id: &m.id,
                name: &m.name,
                kind: "module",
                module: None,
                owner: None,
            });
        }
    }
    for f in program
        .functions
        .values()
        .filter(|f| module.is_none_or(|id| id == f.module))
    {
        symbols.push(Symbol {
            id: &f.id,
            name: &f.name,
            kind: "function",
            module: Some(&f.module),
            owner: None,
        });
    }
    for t in program
        .types
        .values()
        .filter(|t| module.is_none_or(|id| id == t.module))
    {
        symbols.push(Symbol {
            id: &t.id,
            name: &t.name,
            kind: "sum_type",
            module: Some(&t.module),
            owner: None,
        });
        for case in &t.cases {
            symbols.push(Symbol {
                id: &case.id,
                name: &case.name,
                kind: "constructor",
                module: Some(&t.module),
                owner: Some(&t.id),
            });
        }
    }

    let mut hits = Vec::new();
    for s in symbols {
        let mut direct = terms(s.name);
        direct.extend(terms(s.id));
        let mut context = BTreeSet::new();
        if let Some(m) = s.module.and_then(|id| program.modules.get(id)) {
            context.extend(terms(&m.name));
            context.extend(terms(&m.id));
        }
        if let Some(t) = s.owner.and_then(|id| program.types.get(id)) {
            context.extend(terms(&t.name));
            context.extend(terms(&t.id));
        }
        let matched: Vec<_> = requested
            .iter()
            .filter(|t| direct.contains(*t) || context.contains(*t))
            .collect();
        if matched.is_empty() {
            continue;
        }
        // A direct hit contributes two points, an enclosing name or ID one.
        // An exact name/ID outranks any combination of non-exact matches.
        let exact = query.eq_ignore_ascii_case(s.id) || query.eq_ignore_ascii_case(s.name);
        let score = matched.len()
            + requested.intersection(&direct).count()
            + usize::from(exact) * (2 * requested.len() + 1);
        let mut item = json!({"id": s.id, "name": s.name, "kind": s.kind,
                              "score": score, "matched_terms": matched});
        if let Some(module) = s.module {
            item["module"] = json!(module);
        }
        if let Some(owner) = s.owner {
            item["type"] = json!(owner);
        }
        hits.push((score, s.id, item));
    }
    hits.sort_unstable_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(b.1)));
    hits.into_iter()
        .take(limit)
        .map(|(_, _, item)| item)
        .collect()
}
