//! Public semantic operations. Each call observes one snapshot.
use crate::{
    lang::{self, Checked},
    model::{Case, Contract, Diagnostic, Function, Module, Param, Program, Ty, Value, identifier},
    store::{Calls, Error, Result, Store},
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
    Init {},
    Head {},
    BeginTransaction {},
    CommitTransaction {},
    RollbackTransaction {},
    ApplyEdits {
        edits: Vec<Op>,
    },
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
    UpdateSignature {
        id: String,
        params: Vec<Param>,
        returns: Ty,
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
    ExportProgram {},
    ListModules {},
    ListTypes {},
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
    Validate {
        #[serde(default)]
        profile: bool,
    },
    Verify {
        id: String,
    },
    Run {
        id: String,
        args: Vec<Value>,
    },
    Compile {},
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
                | Self::UpdateSignature { .. }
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

pub(crate) fn checked(p: &Program) -> std::result::Result<Checked, Vec<Diagnostic>> {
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

#[derive(Clone, Default)]
struct Evidence {
    tests: Vec<Json>,
    diagnostics: Vec<Json>,
    verification: Option<Json>,
}

fn evaluate(c: &Checked, f: &Function) -> Evidence {
    let id = &f.id;
    let mut outcome = Evidence::default();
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
            outcome.diagnostics.push(json!(d));
        }
        outcome.tests.push(
            json!({"entity":id,"name":t.name,"args":t.args,"expected":t.expected,"passed":passed,
                "actual":r.as_ref().ok(),"diagnostic":r.as_ref().err()}),
        );
    }
    if !f.contract.requires.is_empty() || !f.contract.ensures.is_empty() {
        let report = c.verify(id);
        if report["status"] == "disproven" {
            let mut d = json!(Diagnostic::new(
                "CONTRACT_DISPROVEN",
                id,
                "contract",
                "A well-typed input violates a contract obligation"
            ));
            d["counterexample"] = report["counterexample"].clone();
            outcome.diagnostics.push(d);
        }
        outcome.verification = Some(report);
    }
    outcome
}

struct Validated {
    program: Program,
    checked: Checked,
    outcomes: BTreeMap<String, Evidence>,
}

/// A JSONL connection retains at most one statically valid, normalized snapshot.
#[derive(Default)]
pub struct Session {
    previous: Option<Validated>,
}

fn impacted(program: &Program, checked: &Checked, previous: &Program) -> BTreeSet<String> {
    let calls = call_index(program, checked);
    let callers = reverse(&calls);
    let mut pending: Vec<_> = program
        .functions
        .iter()
        .filter(|(id, f)| previous.functions.get(*id) != Some(f))
        .map(|(id, _)| id.as_str())
        .collect();
    let mut affected = BTreeSet::new();
    while let Some(id) = pending.pop() {
        if affected.insert(id.to_owned())
            && let Some(users) = callers.get(id)
        {
            pending.extend(users);
        }
    }
    affected
}

impl Session {
    fn validate(&mut self, mut p: Program, profile: bool) -> (Json, Option<&Validated>) {
        let previous = self.previous.as_ref();
        let prepared = (|| {
            let ds = check_structure(&p);
            if !ds.is_empty() {
                return Err(ds);
            }
            let prior = previous.map(|s| (&s.program, &s.checked));
            let (original, reused) = lang::incremental::check(&p, prior)?;
            // A draft can be ill-typed at offsets in its original spelling. Check it
            // before printing, then check changed canonical source again.
            if normalize(&mut p, previous.map(|s| &s.program))? {
                let (canonical, _) = lang::incremental::check(&p, prior)?;
                Ok((canonical, reused))
            } else {
                Ok((original, reused))
            }
        })();
        let (c, reused) = match prepared {
            Ok(value) => value,
            Err(ds) => {
                return (
                    json!({"valid":false,"static":"failed","diagnostics":ds,"tests":[],"verification":{}}),
                    None,
                );
            }
        };
        let changed = previous.map(|old| impacted(&p, &c, &old.program));
        let mut outcomes = BTreeMap::new();
        let mut diagnostics = Vec::new();
        let mut tests = Vec::new();
        let mut verification = BTreeMap::new();
        let mut evidence_reused = 0;
        for (id, f) in &p.functions {
            let cached = previous
                .filter(|_| changed.as_ref().is_some_and(|set| !set.contains(id)))
                .and_then(|s| s.outcomes.get(id));
            let outcome = if let Some(cached) = cached {
                evidence_reused += 1;
                cached.clone()
            } else {
                evaluate(&c, f)
            };
            diagnostics.extend(outcome.diagnostics.iter().cloned());
            tests.extend(outcome.tests.iter().cloned());
            if let Some(v) = &outcome.verification {
                verification.insert(id.clone(), v.clone());
            }
            outcomes.insert(id.clone(), outcome);
        }
        let mut report = json!({"valid":diagnostics.is_empty(),"static":"established","diagnostics":diagnostics,"tests":tests,"verification":verification});
        if profile {
            report["work"] = json!({"functions":p.functions.len(),"elaboration_reused":reused,"evidence_reused":evidence_reused});
        }
        self.previous = Some(Validated {
            program: p,
            checked: c,
            outcomes,
        });
        (report, self.previous.as_ref())
    }
}

fn normalize(
    p: &mut Program,
    previous: Option<&Program>,
) -> std::result::Result<bool, Vec<Diagnostic>> {
    let mut changed = false;
    for f in p.functions.values_mut() {
        if previous
            .and_then(|prior| prior.functions.get(&f.id))
            .is_some_and(|old| old.body == f.body && old.contract == f.contract)
        {
            continue;
        }
        let requires = f
            .contract
            .requires
            .iter_mut()
            .enumerate()
            .map(|(i, s)| (format!("contract.requires[{i}]"), s));
        let ensures = f
            .contract
            .ensures
            .iter_mut()
            .enumerate()
            .map(|(i, s)| (format!("contract.ensures[{i}]"), s));
        for (field, source) in std::iter::once(("body".to_owned(), &mut f.body))
            .chain(requires)
            .chain(ensures)
        {
            let canonical = lang::canonical_expression(source)
                .map_err(|msg| vec![Diagnostic::new("E_CANONICAL", &f.id, &field, msg)])?;
            changed |= *source != canonical;
            *source = canonical;
        }
    }
    Ok(changed)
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
        UpdateSignature {
            id,
            params,
            returns,
        } => {
            let f = p.functions.get_mut(&id).ok_or_else(|| missing(&id))?;
            f.params = params;
            f.returns = returns;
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

fn call_index(p: &Program, c: &Checked) -> Calls {
    p.functions
        .keys()
        .map(|id| (id.clone(), c.dependencies(id)))
        .collect()
}

fn reverse(calls: &Calls) -> BTreeMap<&str, BTreeSet<&str>> {
    let mut callers: BTreeMap<&str, BTreeSet<&str>> = BTreeMap::new();
    for (id, dependencies) in calls {
        for dep in dependencies {
            callers.entry(dep).or_default().insert(id);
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
    Session::default().execute(store, request)
}

impl Session {
    pub fn execute(&mut self, store: &Store, request: Request) -> Result<Json> {
        use Op::*;
        let Request { op, tx, revision } = request;
        let bad_view = || Error::new("INVALID_VIEW", "Choose one compatible snapshot selector");
        if tx.is_some() && revision.is_some() {
            return Err(bad_view());
        }
        if matches!(op, Init {} | Head {} | BeginTransaction {}) {
            if tx.is_some() || revision.is_some() {
                return Err(bad_view());
            }
            return match op {
                Init {} => Ok(json!({"revision":store.init()?})),
                Head {} => Ok(json!({"revision":store.head()?})),
                _ => {
                    store.head()?;
                    let _lock = store.lock()?;
                    let (tx, base) = store.begin()?;
                    Ok(json!({"tx":tx,"base":base}))
                }
            };
        }
        if op.edits()
            || matches!(
                op,
                ApplyEdits { .. } | CommitTransaction {} | RollbackTransaction {}
            )
        {
            let id = tx
                .as_deref()
                .ok_or_else(|| Error::new("TX_REQUIRED", "Supply a transaction ID"))?;
            let _lock = store.lock()?;
            if matches!(op, RollbackTransaction {}) {
                store.rollback(id)?;
                return Ok(json!({"rolled_back":true}));
            }
            let mut d = store.draft(id)?;
            if matches!(op, CommitTransaction {}) {
                store.ensure_current(&d.base)?;
                let (report, candidate) = self.validate(d.program, false);
                let Some(candidate) = candidate.filter(|_| report["valid"] == true) else {
                    return Err(Error::new(
                        "VALIDATION_FAILED",
                        "Draft failed validation and remains available",
                    )
                    .details(report));
                };
                d.program = candidate.program.clone();
                let calls = call_index(&d.program, &candidate.checked);
                return Ok(json!({"revision":store.commit(id,d,calls)?}));
            }
            let result = if let ApplyEdits { edits } = op {
                let count = edits.len();
                for (index, operation) in edits.into_iter().enumerate() {
                    if !operation.edits() {
                        return Err(Error::new(
                            "BATCH_OPERATION",
                            "A batch accepts individual draft edits only",
                        )
                        .details(json!({"index":index})));
                    }
                    edit(operation, &mut d.program).map_err(|e| {
                        Error::new("BATCH_EDIT_FAILED", "A draft edit failed")
                            .details(json!({"index":index,"cause":e}))
                    })?;
                }
                json!({"updated":true,"count":count})
            } else {
                edit(op, &mut d.program)?;
                json!({"updated":true})
            };
            // Only publish the updated draft after every operation has succeeded.
            store.save(id, &d)?;
            return Ok(result);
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
        let (p, calls) = if let Some(id) = tx {
            (store.draft(&id)?.program, None)
        } else {
            let revision = match revision {
                Some(id) => id,
                None => store.head()?,
            };
            read_for_query(store, &revision, &op)?
        };
        match op {
            ListTypes {} => Ok(json!([type_info(Ty::Bool), type_info(Ty::Int)])),
            ListModules {} => Ok(json!(p.modules.values().collect::<Vec<_>>())),
            ExportProgram {} => Ok(json!(p)),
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
            Validate { profile } => Ok(self.validate(p, profile).0),
            Compile {} => Ok(json!(compile(&p)?)),
            _ => analyze(op, &p, calls.as_ref()),
        }
    }
}

/// Select the entity blobs needed for this operation from one immutable manifest.
/// Legacy format 1 has no index, so its graph queries must check all functions.
fn read_for_query(store: &Store, revision: &str, op: &Op) -> Result<(Program, Option<Calls>)> {
    use Op::*;
    let mut r = store.manifest(revision)?;
    match op {
        ListTypes {} => {
            r.modules.clear();
            r.functions.clear();
        }
        ListModules {} => r.functions.clear(),
        InspectSymbol { id } => {
            r.modules.retain(|key, _| key == id);
            r.functions.retain(|key, _| key == id);
        }
        GetSignature { id }
        | GetContract { id }
        | GetImplementation { id }
        | Project { id: Some(id) } => {
            r.modules.clear();
            r.functions.retain(|key, _| key == id);
        }
        GetDependencies { .. } | GetCallers { .. } | GetDependents { .. } | GetImpact { .. }
            if r.calls.is_some() =>
        {
            r.modules.clear();
            r.functions.clear();
        }
        GetContext { id } if r.calls.is_some() => {
            let deps = r.calls.as_ref().and_then(|calls| calls.get(id));
            r.modules.clear();
            r.functions
                .retain(|key, _| key == id || deps.is_some_and(|ids| ids.contains(key)));
        }
        _ => (),
    }
    Ok((store.load_records(&r)?, r.calls))
}

fn analyze(op: Op, p: &Program, persisted: Option<&Calls>) -> Result<Json> {
    use Op::*;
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
    if matches!(op, Verify { .. } | Run { .. }) {
        let c = checked(p).map_err(invalid)?;
        function(p, id)?;
        return match op {
            Verify { .. } => Ok(c.verify(id)),
            Run { ref args, .. } => c
                .run(id, args)
                .map(|v| json!(v))
                .map_err(|d| Error::new("EXECUTION_FAILED", &d.message).details(json!(d))),
            _ => unreachable!(),
        };
    }
    let computed;
    let calls = if let Some(calls) = persisted {
        calls
    } else {
        computed = call_index(p, &checked(p).map_err(invalid)?);
        &computed
    };
    let dependencies = calls.get(id).ok_or_else(|| missing(id))?;
    match op {
        GetContext { .. } => {
            let f = function(p, id)?;
            let deps: Vec<_> = dependencies
                .iter()
                .map(|dep| function(p, dep).map(signature))
                .collect::<Result<_>>()?;
            Ok(json!({"function":f,"dependencies":deps,"effects":[]}))
        }
        GetDependencies { .. } => Ok(json!(dependencies)),
        GetDependents { .. } | GetCallers { .. } => Ok(json!(
            reverse(calls).remove(id.as_str()).unwrap_or_default()
        )),
        GetImpact { .. } => {
            let callers = reverse(calls);
            let mut affected = BTreeSet::new();
            let mut pending = vec![id.as_str()];
            while let Some(next) = pending.pop() {
                if affected.insert(next)
                    && let Some(parents) = callers.get(next)
                {
                    pending.extend(parents);
                }
            }
            Ok(json!({"id":id,"affected":affected}))
        }
        _ => unreachable!(),
    }
}
