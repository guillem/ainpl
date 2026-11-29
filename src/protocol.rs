//! Public semantic operations. Each call observes one snapshot.
use crate::{
    lang::{self, Checked},
    model::{Case, Contract, Diagnostic, Function, Module, Program, Ty, Value, identifier},
    store::{Error, Result, Store},
};
use serde::Deserialize;
use serde_json::{Value as Json, json};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
pub struct Request {
    pub tx: Option<String>,
    pub revision: Option<String>,
    #[serde(flatten)]
    pub op: Op,
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Op {
    Init,
    Head,
    BeginTransaction,
    CommitTransaction,
    RollbackTransaction,
    CreateModule {
        module: Module,
    },
    CreateFunction {
        function: Function,
    },
    ReplaceImplementation {
        id: String,
        body: String,
    },
    RenameSymbol {
        id: String,
        name: String,
    },
    MoveSymbol {
        id: String,
        module: String,
    },
    UpdateContract {
        id: String,
        contract: Contract,
    },
    AddTest {
        id: String,
        test: Case,
    },
    ImportProgram {
        program: Program,
    },
    ExportProgram,
    ListModules,
    ListTypes,
    SearchSymbols {
        #[serde(default)]
        query: String,
        module: Option<String>,
    },
    InspectSymbol {
        id: String,
    },
    GetSignature {
        id: String,
    },
    GetContract {
        id: String,
    },
    GetImplementation {
        id: String,
    },
    GetContext {
        id: String,
    },
    GetDependencies {
        id: String,
    },
    GetDependents {
        id: String,
    },
    GetCallers {
        id: String,
    },
    GetImpact {
        id: String,
    },
    Project {
        id: Option<String>,
    },
    Validate,
    Verify {
        id: String,
    },
    Run {
        id: String,
        args: Vec<Value>,
    },
    Compile,
    DiffRevisions {
        from: String,
        to: Option<String>,
    },
}

impl Op {
    fn edits(&self) -> bool {
        matches!(
            self,
            Self::CreateModule { .. }
                | Self::CreateFunction { .. }
                | Self::ReplaceImplementation { .. }
                | Self::RenameSymbol { .. }
                | Self::MoveSymbol { .. }
                | Self::UpdateContract { .. }
                | Self::AddTest { .. }
                | Self::ImportProgram { .. }
        )
    }
}

fn missing(id: &str) -> Error {
    Error::new("SYMBOL_MISSING", format!("Unknown symbol '{id}'"))
}

fn function<'a>(p: &'a Program, id: &str) -> Result<&'a Function> {
    p.functions.get(id).ok_or_else(|| missing(id))
}

fn check_structure(p: &Program) -> Vec<Diagnostic> {
    let mut ds = Vec::new();
    let mut ids = BTreeSet::from(["int", "bool"]);
    let mut names = BTreeSet::new();
    for (key, id, name, namespace) in p
        .modules
        .iter()
        .map(|(k, m)| (k, &m.id, &m.name, None))
        .chain(
            p.functions
                .iter()
                .map(|(k, f)| (k, &f.id, &f.name, Some(&f.module))),
        )
    {
        if key != id || !identifier(id) || !ids.insert(id) {
            ds.push(Diagnostic::new(
                "ENTITY_ID",
                id,
                "id",
                "Entity ID must be unique, match its map key and be an ASCII identifier",
            ));
        }
        if !identifier(name) || !names.insert((namespace, name)) {
            ds.push(Diagnostic::new(
                "ENTITY_NAME",
                id,
                "name",
                "Expected a unique ASCII identifier in this namespace",
            ));
        }
        if let Some(module) = namespace
            && !p.modules.contains_key(module)
        {
            ds.push(Diagnostic::new(
                "MODULE_MISSING",
                id,
                "module",
                format!("Unknown module '{module}'"),
            ));
        }
    }
    for f in p.functions.values() {
        let mut cases = BTreeSet::new();
        for (i, t) in f.tests.iter().enumerate() {
            if t.name.is_empty() || !cases.insert(&t.name) {
                ds.push(Diagnostic::new(
                    "TEST_NAME",
                    &f.id,
                    &format!("tests[{i}].name"),
                    "Test names must be nonempty and unique per function",
                ));
            }
        }
    }
    ds
}

fn checked(p: &Program) -> std::result::Result<Checked, Vec<Diagnostic>> {
    let ds = check_structure(p);
    if ds.is_empty() {
        lang::check(p)
    } else {
        Err(ds)
    }
}

fn invalid(ds: Vec<Diagnostic>) -> Error {
    Error::new("VALIDATION_FAILED", "Static validation failed").details(json!({"diagnostics":ds}))
}

pub fn compile(p: &Program) -> Result<Vec<u8>> {
    Ok(checked(p).map_err(invalid)?.wasm())
}

fn validate(p: &Program) -> Json {
    let c = match checked(p) {
        Ok(c) => c,
        Err(ds) => {
            return json!({"valid":false,"static":"failed","diagnostics":ds,"tests":[],"verification":{}});
        }
    };
    let mut diagnostics = Vec::new();
    let mut tests = Vec::new();
    let mut verification = BTreeMap::new();
    for (id, f) in &p.functions {
        for (i, t) in f.tests.iter().enumerate() {
            let r = c.run(id, &t.args);
            let passed = matches!(&r, Ok(v) if *v == t.expected);
            if !passed {
                let mut d = Diagnostic::new(
                    "TEST_FAILED",
                    id,
                    &format!("tests[{i}]"),
                    format!("Test '{}' failed", t.name),
                );
                d.expected = Some(json!(t.expected).to_string());
                d.actual = Some(match &r {
                    Ok(v) => json!(v).to_string(),
                    Err(e) => format!("{}: {}", e.code, e.message),
                });
                diagnostics.push(json!(d));
            }
            tests.push(json!({"entity":id,"name":t.name,"args":t.args,"expected":t.expected,"passed":passed,
                "actual":r.as_ref().ok(),"diagnostic":r.as_ref().err()}));
        }
        if !f.contract.requires.is_empty() || !f.contract.ensures.is_empty() {
            let report = c.verify(id);
            if report["status"] == "disproven" {
                let mut d = json!(Diagnostic::new(
                    "CONTRACT_DISPROVEN",
                    id,
                    "contract",
                    "A legal input violates the contract"
                ));
                d["counterexample"] = report["counterexample"].clone();
                diagnostics.push(d);
            }
            verification.insert(id, report);
        }
    }
    json!({"valid":diagnostics.is_empty(),"static":"established","diagnostics":diagnostics,"tests":tests,"verification":verification})
}

fn normalize(p: &mut Program) -> Result<()> {
    for f in p.functions.values_mut() {
        for source in std::iter::once(&mut f.body)
            .chain(&mut f.contract.requires)
            .chain(&mut f.contract.ensures)
        {
            *source = lang::canonical_expression(source)
                .map_err(|s| Error::new("NORMALIZE_FAILED", s))?;
        }
    }
    Ok(())
}

fn edit(op: Op, p: &mut Program) -> Result<()> {
    use Op::*;
    match op {
        ImportProgram { program } => *p = program,
        CreateFunction { function } => {
            if p.functions.contains_key(&function.id) {
                return Err(Error::new("ID_EXISTS", function.id));
            }
            p.functions.insert(function.id.clone(), function);
        }
        CreateModule { module } => {
            if p.modules.contains_key(&module.id) {
                return Err(Error::new("ID_EXISTS", module.id));
            }
            p.modules.insert(module.id.clone(), module);
        }
        RenameSymbol { id, name } => {
            if let Some(m) = p.modules.get_mut(&id) {
                m.name = name;
            } else {
                p.functions.get_mut(&id).ok_or_else(|| missing(&id))?.name = name;
            }
        }
        MoveSymbol { id, module } => {
            p.functions.get_mut(&id).ok_or_else(|| missing(&id))?.module = module
        }
        ReplaceImplementation { id, body } => {
            p.functions.get_mut(&id).ok_or_else(|| missing(&id))?.body = body
        }
        UpdateContract { id, contract } => {
            p.functions
                .get_mut(&id)
                .ok_or_else(|| missing(&id))?
                .contract = contract
        }
        AddTest { id, test } => p
            .functions
            .get_mut(&id)
            .ok_or_else(|| missing(&id))?
            .tests
            .push(test),
        _ => unreachable!("only edits dispatched here"),
    }
    Ok(())
}

fn signature(f: &Function) -> Json {
    json!({"id":f.id,"name":f.name,"module":f.module,"params":f.params,"returns":f.returns,"effects":[]})
}

fn type_info(t: Ty) -> Json {
    json!({"id":t,"name":t,"kind":"primitive_type"})
}

fn symbol(p: &Program, id: &str) -> Result<Json> {
    match id {
        "int" => Ok(type_info(Ty::Int)),
        "bool" => Ok(type_info(Ty::Bool)),
        _ if p.modules.contains_key(id) => Ok(json!(p.modules[id])),
        _ => Ok(json!(function(p, id)?)),
    }
}

fn projection(f: &Function) -> String {
    let params = f
        .params
        .iter()
        .map(|p| format!("{}: {}", p.name, p.ty))
        .collect::<Vec<_>>()
        .join(", ");
    let mut text = format!(
        "{}::{} @{}({params}) -> {}\n",
        f.module, f.name, f.id, f.returns
    );
    for clause in &f.contract.requires {
        text.push_str(&format!("  requires {clause}\n"));
    }
    for clause in &f.contract.ensures {
        text.push_str(&format!("  ensures {clause}\n"));
    }
    text.push_str(&format!("  = {}", f.body));
    for case in &f.tests {
        text.push_str(&format!(
            "\n  test {} {} => {}",
            json!(case.name),
            json!(case.args),
            json!(case.expected)
        ));
    }
    text
}

fn reverse(c: &Checked, p: &Program) -> BTreeMap<String, BTreeSet<String>> {
    let mut callers: BTreeMap<String, BTreeSet<String>> = BTreeMap::new();
    for id in p.functions.keys() {
        for dep in c.dependencies(id) {
            callers.entry(dep).or_default().insert(id.clone());
        }
    }
    callers
}

fn diff_kind<T: serde::Serialize>(
    kind: &str,
    a: &BTreeMap<String, T>,
    b: &BTreeMap<String, T>,
    changes: &mut Vec<Json>,
) {
    for id in a.keys().chain(b.keys()).collect::<BTreeSet<_>>() {
        let (change, fields) = match (a.get(id), b.get(id)) {
            (Some(l), Some(r)) => {
                let l = json!(l);
                let r = json!(r);
                let fields: Vec<_> = l
                    .as_object()
                    .unwrap()
                    .keys()
                    .filter(|k| l[*k] != r[*k])
                    .cloned()
                    .collect();
                if fields.is_empty() {
                    continue;
                }
                ("modified", fields)
            }
            (Some(_), None) => ("removed", vec![]),
            (None, Some(_)) => ("added", vec![]),
            _ => unreachable!(),
        };
        changes.push(json!({"id":id,"kind":kind,"change":change,"fields":fields}));
    }
}

pub fn execute(store: &Store, request: Request) -> Result<Json> {
    use Op::*;
    let Request { op, tx, revision } = request;
    let bad_view = || Error::new("INVALID_VIEW", "Choose one compatible snapshot selector");
    if tx.is_some() && revision.is_some() {
        return Err(bad_view());
    }
    if matches!(op, Init | Head | BeginTransaction) {
        if tx.is_some() || revision.is_some() {
            return Err(bad_view());
        }
        return match op {
            Init => Ok(json!({"revision":store.init()?})),
            Head => Ok(json!({"revision":store.head()?})),
            _ => {
                store.head()?;
                let _lock = store.lock()?;
                let (tx, base) = store.begin()?;
                Ok(json!({"tx":tx,"base":base}))
            }
        };
    }
    if op.edits() || matches!(op, CommitTransaction | RollbackTransaction) {
        let id = tx
            .as_deref()
            .ok_or_else(|| Error::new("TX_REQUIRED", "Supply a transaction ID"))?;
        let _lock = store.lock()?;
        if matches!(op, RollbackTransaction) {
            store.rollback(id)?;
            return Ok(json!({"rolled_back":true}));
        }
        let mut d = store.draft(id)?;
        if matches!(op, CommitTransaction) {
            store.ensure_current(&d.base)?;
            let report = validate(&d.program);
            if report["valid"] != true {
                return Err(Error::new(
                    "VALIDATION_FAILED",
                    "Draft failed validation and remains available",
                )
                .details(report));
            }
            normalize(&mut d.program)?;
            return Ok(json!({"revision":store.commit(id,d)?}));
        }
        edit(op, &mut d.program)?;
        store.save(id, &d)?;
        return Ok(json!({"updated":true}));
    }
    if let DiffRevisions { from, to } = op {
        if revision.is_some() || (tx.is_some() && to.is_some()) {
            return Err(bad_view());
        }
        let a = store.load(&from)?;
        let b = if let Some(id) = tx {
            store.draft(&id)?.program
        } else {
            store.load(&match to {
                Some(id) => id,
                None => store.head()?,
            })?
        };
        let mut changes = Vec::new();
        diff_kind("module", &a.modules, &b.modules, &mut changes);
        diff_kind("function", &a.functions, &b.functions, &mut changes);
        return Ok(json!({"changes":changes}));
    }
    let p = if let Some(id) = tx {
        store.draft(&id)?.program
    } else {
        store.load(&match revision {
            Some(id) => id,
            None => store.head()?,
        })?
    };
    match op {
        ListTypes => Ok(json!([type_info(Ty::Bool), type_info(Ty::Int)])),
        ListModules => Ok(json!(p.modules.values().collect::<Vec<_>>())),
        ExportProgram => Ok(json!(p)),
        SearchSymbols { query, module } => {
            let mut hits = Vec::new();
            if module.is_none() {
                for t in [Ty::Bool, Ty::Int] {
                    if t.id().contains(&query) {
                        hits.push(type_info(t));
                    }
                }
                for m in p
                    .modules
                    .values()
                    .filter(|m| m.id.contains(&query) || m.name.contains(&query))
                {
                    hits.push(json!({"id":m.id,"name":m.name,"kind":"module"}));
                }
            }
            for f in p.functions.values().filter(|f| {
                (module.is_none() || module.as_ref() == Some(&f.module))
                    && (f.id.contains(&query) || f.name.contains(&query))
            }) {
                hits.push(json!({"id":f.id,"name":f.name,"kind":"function","module":f.module}));
            }
            Ok(json!(hits))
        }
        InspectSymbol { id } => symbol(&p, &id),
        GetSignature { id } => Ok(signature(function(&p, &id)?)),
        GetContract { id } => Ok(json!(function(&p, &id)?.contract)),
        GetImplementation { id } => Ok(json!(function(&p, &id)?.body)),
        Project { id } => Ok(json!(match id {
            Some(id) => projection(function(&p, &id)?),
            None => p
                .functions
                .values()
                .map(projection)
                .collect::<Vec<_>>()
                .join("\n\n"),
        })),
        Validate => Ok(validate(&p)),
        Compile => Ok(json!(compile(&p)?)),
        _ => analyze(op, &p),
    }
}

fn analyze(op: Op, p: &Program) -> Result<Json> {
    use Op::*;
    let c = checked(p).map_err(invalid)?;
    let id = match &op {
        GetContext { id }
        | GetDependencies { id }
        | GetCallers { id }
        | GetDependents { id }
        | GetImpact { id }
        | Verify { id }
        | Run { id, .. } => id,
        _ => unreachable!("only analysis operations dispatched here"),
    };
    let f = function(p, id)?;
    match op {
        GetContext { .. } => {
            let deps: Vec<_> = c
                .dependencies(id)
                .iter()
                .map(|dep| signature(&p.functions[dep]))
                .collect();
            Ok(json!({"function":f,"dependencies":deps,"effects":[]}))
        }
        GetDependencies { .. } => Ok(json!(c.dependencies(id))),
        GetDependents { .. } | GetCallers { .. } => {
            Ok(json!(reverse(&c, p).remove(id).unwrap_or_default()))
        }
        GetImpact { .. } => {
            let callers = reverse(&c, p);
            let mut affected = BTreeSet::new();
            let mut pending = vec![id];
            while let Some(next) = pending.pop() {
                if affected.insert(next)
                    && let Some(parents) = callers.get(next)
                {
                    pending.extend(parents);
                }
            }
            Ok(json!({"id":id,"affected":affected}))
        }
        Verify { .. } => Ok(c.verify(id)),
        Run { ref args, .. } => c
            .run(id, args)
            .map(|v| json!(v))
            .map_err(|d| Error::new("EXECUTION_FAILED", &d.message).details(json!(d))),
        _ => unreachable!(),
    }
}
