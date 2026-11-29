//! Public semantic operations. Each call observes one snapshot.
use crate::{
    lang::{self, Checked},
    model::{
        Case, Constructor, Contract, Diagnostic, Function, Module, Param, Program, SumType, Ty,
        Value, identifier,
    },
    store::{Calls, Decision, Error, Proposal, Result, Store},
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
    GetProtection {},
    BeginTransaction {},
    CommitTransaction {},
    ProposeTierChange {},
    ApplyTierChange {
        proposal: Proposal,
        decision: Decision,
    },
    RollbackTransaction {},
    ApplyEdits {
        edits: Vec<Op>,
    },
    CreateModule {
        module: Module,
    },
    CreateType {
        declaration: SumType,
    },
    UpdateTypeCases {
        id: String,
        cases: Vec<Constructor>,
    },
    CreateFunction {
        function: Function,
    },
    ReplaceProjection {
        id: String,
        text: String,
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
    FindSymbols {
        query: String,
        module: Option<String>,
        limit: Option<usize>,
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
    GetTypeDependencies {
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
                | Self::CreateType { .. }
                | Self::UpdateTypeCases { .. }
                | Self::ReplaceImplementation { .. }
                | Self::ReplaceProjection { .. }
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
            p.types
                .iter()
                .map(|(k, t)| (k, &t.id, &t.name, Some(&t.module))),
        )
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
    for ty in p.types.values() {
        let mut names = BTreeSet::new();
        if ty.cases.is_empty() {
            ds.push(Diagnostic::new(
                "EMPTY_SUM",
                &ty.id,
                "cases",
                "A sum type needs at least one constructor",
            ));
        }
        for (i, case) in ty.cases.iter().enumerate() {
            let loc = format!("cases[{i}]");
            if !identifier(&case.id) || !ids.insert(&case.id) {
                ds.push(Diagnostic::new(
                    "ENTITY_ID",
                    &ty.id,
                    &loc,
                    "Constructor ID must be a globally unique ASCII identifier",
                ));
            }
            if !identifier(&case.name) || !names.insert(&case.name) {
                ds.push(Diagnostic::new(
                    "ENTITY_NAME",
                    &ty.id,
                    &loc,
                    "Constructor names must be unique ASCII identifiers within a type",
                ));
            }
            if matches!(case.payload, Some(Ty::Named(_))) {
                ds.push(Diagnostic::new(
                    "SUM_PAYLOAD",
                    &ty.id,
                    &loc,
                    "A constructor can carry one int or bool value",
                ));
            }
        }
    }
    for f in p.functions.values() {
        for (location, ty) in f
            .params
            .iter()
            .enumerate()
            .map(|(i, p)| (format!("params[{i}].ty"), &p.ty))
            .chain(std::iter::once(("returns".to_owned(), &f.returns)))
        {
            if let Ty::Named(id) = ty
                && !p.types.contains_key(id)
            {
                ds.push(Diagnostic::new(
                    "TYPE_MISSING",
                    &f.id,
                    &location,
                    format!("Unknown type '{id}'"),
                ));
            }
        }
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
        let previous = previous.filter(|v| v.program.types == p.types);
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
        CreateType { declaration } => {
            if p.types.contains_key(&declaration.id) {
                return Err(Error::new("ID_EXISTS", declaration.id));
            }
            p.types.insert(declaration.id.clone(), declaration);
        }
        UpdateTypeCases { id, cases } => {
            p.types.get_mut(&id).ok_or_else(|| missing(&id))?.cases = cases;
        }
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
            } else if let Some(t) = p.types.get_mut(&id) {
                t.name = name;
            } else if let Some(c) = p
                .types
                .values_mut()
                .flat_map(|t| &mut t.cases)
                .find(|c| c.id == id)
            {
                c.name = name;
            } else {
                p.functions.get_mut(&id).ok_or_else(|| missing(&id))?.name = name;
            }
        }
        MoveSymbol { id, module } => {
            if let Some(t) = p.types.get_mut(&id) {
                t.module = module;
            } else {
                p.functions.get_mut(&id).ok_or_else(|| missing(&id))?.module = module;
            }
        }
        ReplaceProjection { id, text } => {
            let ensure_id = |actual: &str| {
                if actual == id {
                    return Ok(());
                }
                Err(Error::new(
                    "PROJECTION_ID",
                    "Projected ID must match the selected logical ID",
                )
                .details(json!({"expected":id,"actual":actual})))
            };
            if let Some(slot) = p.functions.get_mut(&id) {
                let f = crate::projection::parse(&text)?;
                ensure_id(&f.id)?;
                *slot = f;
            } else {
                let slot = p.types.get_mut(&id).ok_or_else(|| missing(&id))?;
                let t = crate::projection::parse_type(&text)?;
                ensure_id(&t.id)?;
                *slot = t;
            }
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
        _ if p.types.contains_key(id) => Ok(json!(p.types[id])),
        _ => {
            for t in p.types.values() {
                if let Some(c) = t.cases.iter().find(|c| c.id == id) {
                    return Ok(
                        json!({"kind":"constructor","type":t.id,"id":c.id,"name":c.name,"payload":c.payload}),
                    );
                }
            }
            Ok(json!(function(p, id)?))
        }
    }
}

pub(crate) fn type_index(p: &Program, c: &Checked) -> Calls {
    if p.types.is_empty() {
        return Calls::new();
    }
    p.functions
        .keys()
        .map(|id| (id.clone(), c.type_dependencies(id)))
        .collect()
}

pub(crate) fn call_index(p: &Program, c: &Checked) -> Calls {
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
        if matches!(op, GetProtection {}) {
            if tx.is_some() {
                return Err(bad_view());
            }
            let head = match revision {
                Some(r) => r,
                None => store.head()?,
            };
            return store.protection_report(&head);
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
                ApplyEdits { .. }
                    | CommitTransaction {}
                    | RollbackTransaction {}
                    | ProposeTierChange {}
                    | ApplyTierChange { .. }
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
            if matches!(
                op,
                CommitTransaction {} | ProposeTierChange {} | ApplyTierChange { .. }
            ) {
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
                if matches!(op, ProposeTierChange {}) {
                    return store.propose_tier_change(&d);
                }
                let calls = call_index(&d.program, &candidate.checked);
                let type_uses = type_index(&d.program, &candidate.checked);
                if let ApplyTierChange { proposal, decision } = op {
                    return store.apply_tier_change(id, &d, (calls, type_uses), proposal, decision);
                }
                return Ok(json!({"revision":store.commit(id,d,calls,type_uses)?}));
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
            diff_kind("type", &a.types, &b.types, &mut changes);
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
            ListTypes {} => {
                let mut types = vec![type_info(Ty::Bool), type_info(Ty::Int)];
                types.extend(
                    p.types.values().map(
                        |t| json!({"id":t.id,"name":t.name,"module":t.module,"kind":"sum_type"}),
                    ),
                );
                Ok(json!(types))
            }
            ListModules {} => Ok(json!(p.modules.values().collect::<Vec<_>>())),
            ExportProgram {} => Ok(json!(p)),
            FindSymbols {
                query,
                module,
                limit,
            } => Ok(json!(crate::search::find(
                &p,
                &query,
                module.as_deref(),
                limit.unwrap_or(10)
            ))),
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
                for t in p
                    .types
                    .values()
                    .filter(|t| module.as_ref().is_none_or(|scope| scope == &t.module))
                {
                    if t.name.contains(&query) || t.id.contains(&query) {
                        hits.push(
                            json!({"id":t.id,"name":t.name,"module":t.module,"kind":"sum_type"}),
                        );
                    }
                    for c in t
                        .cases
                        .iter()
                        .filter(|c| c.name.contains(&query) || c.id.contains(&query))
                    {
                        hits.push(json!({"id":c.id,"name":c.name,"module":t.module,"kind":"constructor","type":t.id}));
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
                Some(id) => {
                    if let Some(f) = p.functions.get(&id) {
                        crate::projection::render(f)
                    } else {
                        crate::projection::render_type(
                            p.types.get(&id).ok_or_else(|| missing(&id))?,
                        )
                    }
                }
                None => p
                    .types
                    .values()
                    .map(crate::projection::render_type)
                    .chain(p.functions.values().map(crate::projection::render))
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
struct Graph {
    calls: Calls,
    type_uses: Calls,
    case_owners: BTreeMap<String, String>,
}

fn read_for_query(store: &Store, revision: &str, op: &Op) -> Result<(Program, Option<Graph>)> {
    use Op::*;
    let mut r = store.manifest(revision)?;
    match op {
        ListTypes {} => {
            r.modules.clear();
            r.functions.clear();
        }
        ListModules {} => {
            r.functions.clear();
            r.types.clear();
        }
        InspectSymbol { id } => {
            r.types
                .retain(|key, _| key == id || r.constructors.get(id) == Some(key));
            r.modules.retain(|key, _| key == id);
            r.functions.retain(|key, _| key == id);
        }
        Project { id } => {
            r.modules.clear();
            if let Some(id) = id {
                r.functions.retain(|key, _| key == id);
                r.types.retain(|key, _| key == id);
            }
        }
        GetSignature { id } | GetContract { id } | GetImplementation { id } => {
            r.modules.clear();
            r.functions.retain(|key, _| key == id);
            r.types.clear();
        }
        GetTypeDependencies { .. }
        | GetDependencies { .. }
        | GetCallers { .. }
        | GetDependents { .. }
        | GetImpact { .. }
            if r.calls.is_some() =>
        {
            r.modules.clear();
            r.functions.clear();
            r.types.clear();
        }
        GetContext { id } if r.calls.is_some() => {
            let deps = r.calls.as_ref().and_then(|calls| calls.get(id));
            r.modules.clear();
            r.functions
                .retain(|key, _| key == id || deps.is_some_and(|ids| ids.contains(key)));
            let types = r.type_uses.get(id);
            r.types
                .retain(|key, _| types.is_some_and(|used| used.contains(key)));
        }
        _ => (),
    }
    let p = store.load_records(&r)?;
    Ok((
        p,
        r.calls.map(|calls| Graph {
            calls,
            type_uses: r.type_uses,
            case_owners: r.constructors,
        }),
    ))
}

fn analyze(op: Op, p: &Program, persisted: Option<&Graph>) -> Result<Json> {
    use Op::*;
    let id = match &op {
        GetContext { id }
        | GetTypeDependencies { id }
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
    let graph = if let Some(graph) = persisted {
        graph
    } else {
        let c = checked(p).map_err(invalid)?;
        computed = Graph {
            calls: call_index(p, &c),
            type_uses: type_index(p, &c),
            case_owners: p
                .types
                .values()
                .flat_map(|t| t.cases.iter().map(|case| (case.id.clone(), t.id.clone())))
                .collect(),
        };
        &computed
    };
    if matches!(op, GetImpact { .. }) {
        let mut pending = vec![id.as_str()];
        if !graph.calls.contains_key(id) {
            let owner = graph
                .case_owners
                .get(id)
                .or_else(|| graph.case_owners.values().find(|t| *t == id))
                .ok_or_else(|| missing(id))?;
            pending.push(owner);
            pending.extend(
                graph
                    .type_uses
                    .iter()
                    .filter(|(_, used)| used.contains(owner))
                    .map(|(f, _)| f.as_str()),
            );
        }
        let callers = reverse(&graph.calls);
        let mut affected = BTreeSet::new();
        while let Some(next) = pending.pop() {
            if affected.insert(next)
                && let Some(parents) = callers.get(next)
            {
                pending.extend(parents);
            }
        }
        return Ok(json!({"id":id,"affected":affected}));
    }
    let dependencies = graph.calls.get(id).ok_or_else(|| missing(id))?;
    match op {
        GetContext { .. } => {
            let f = function(p, id)?;
            let deps: Vec<_> = dependencies
                .iter()
                .map(|dep| function(p, dep).map(signature))
                .collect::<Result<_>>()?;
            let mut result = json!({"function":f,"dependencies":deps,"effects":[]});
            if let Some(types) = graph.type_uses.get(id).filter(|used| !used.is_empty()) {
                let declarations = types
                    .iter()
                    .map(|id| p.types.get(id).ok_or_else(|| missing(id)))
                    .collect::<Result<Vec<_>>>()?;
                result["types"] = json!(declarations);
            }
            Ok(result)
        }
        GetDependencies { .. } => Ok(json!(dependencies)),
        GetTypeDependencies { .. } => {
            Ok(json!(graph.type_uses.get(id).cloned().unwrap_or_default()))
        }
        GetDependents { .. } | GetCallers { .. } => Ok(json!(
            reverse(&graph.calls)
                .remove(id.as_str())
                .unwrap_or_default()
        )),
        _ => unreachable!(),
    }
}
