//! Immutable entity records, revision manifests and an atomically replaced head.
mod governance;
mod protection;
pub use governance::{Authority, Decision, Proposal};
use protection::Protection;

use crate::model::{Function, Module, Program, SumType};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, File, OpenOptions},
    io::{self, Write},
    path::{Path, PathBuf},
};
use tempfile::{Builder, NamedTempFile};

#[derive(Debug, Serialize)]
pub struct Error {
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub details: Option<Value>,
}

impl Error {
    pub fn new(code: &str, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
            details: None,
        }
    }
    pub fn details(mut self, details: Value) -> Self {
        self.details = Some(details);
        self
    }
}

impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        Self::new("STORE_IO", e.to_string())
    }
}
impl From<serde_json::Error> for Error {
    fn from(e: serde_json::Error) -> Self {
        Self::new("INVALID_JSON", e.to_string())
    }
}
pub type Result<T> = std::result::Result<T, Error>;

pub(crate) type Calls = BTreeMap<String, BTreeSet<String>>;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Revision {
    format: u32,
    parent: Option<String>,
    pub(crate) modules: BTreeMap<String, String>,
    pub(crate) functions: BTreeMap<String, String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) calls: Option<Calls>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub(crate) types: BTreeMap<String, String>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub(crate) constructors: BTreeMap<String, String>,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub(crate) type_uses: Calls,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    protection: Option<Protection>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Draft {
    pub base: String,
    pub program: Program,
}

fn encode<T: Serialize>(value: &T) -> Result<Vec<u8>> {
    let mut bytes = serde_json::to_vec_pretty(value)?;
    bytes.push(b'\n');
    Ok(bytes)
}

fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn is_digest(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

// Caller creates the parent directory. Sync data before publishing the directory entry.
fn replace(path: &Path, bytes: &[u8]) -> Result<()> {
    let dir = path.parent().expect("store paths have a parent");
    let mut tmp = NamedTempFile::new_in(dir)?;
    tmp.write_all(bytes)?;
    tmp.as_file().sync_all()?;
    tmp.persist(path).map_err(|e| e.error)?;
    File::open(dir)
        .and_then(|file| file.sync_all())
        .map_err(|e| {
            Error::new(
                "DIRECTORY_SYNC_FAILED",
                format!(
                    "Replaced {} but could not sync its directory: {e}",
                    path.display()
                ),
            )
        })?;
    Ok(())
}

pub struct Store(pub PathBuf);

impl Store {
    fn path(&self, name: &str) -> PathBuf {
        self.0.join(name)
    }

    pub fn init(&self) -> Result<String> {
        fs::create_dir_all(&self.0)?;
        let _lock = self.lock()?;
        if self.path("HEAD").try_exists()? {
            let head = self.head()?;
            self.load(&head)?;
            return Ok(head);
        }
        for dir in ["entities", "revisions", "drafts"] {
            fs::create_dir_all(self.path(dir))?;
        }
        if !self.path(".gitignore").try_exists()? {
            replace(&self.path(".gitignore"), b"/drafts/\n/write.lock\n.tmp*\n")?;
        }
        self.publish(None, &Program::default(), Calls::new(), Calls::new(), None)
    }

    pub fn lock(&self) -> Result<File> {
        let file = OpenOptions::new()
            .create(true)
            .truncate(false)
            .read(true)
            .write(true)
            .open(self.path("write.lock"))?;
        file.lock()?;
        Ok(file)
    }

    pub fn head(&self) -> Result<String> {
        let head = fs::read_to_string(self.path("HEAD")).map_err(|e| {
            if e.kind() == io::ErrorKind::NotFound {
                Error::new(
                    "STORE_MISSING",
                    "No committed program at this path. Initialize it with init.",
                )
            } else {
                e.into()
            }
        })?;
        let head = head.trim_end();
        if !is_digest(head) {
            return Err(Error::new(
                "STORE_CORRUPT",
                "HEAD must contain a SHA-256 digest",
            ));
        }
        Ok(head.into())
    }

    fn put<T: Serialize>(&self, dir: &str, item: &T) -> Result<String> {
        let bytes = encode(item)?;
        let id = digest(&bytes);
        let path = self.path(dir).join(format!("{id}.json"));
        // A previously corrupted object must never be referenced by a new commit.
        if path.try_exists()? {
            if fs::read(&path)? != bytes {
                return Err(Error::new(
                    "STORE_CORRUPT",
                    format!("Digest mismatch at {}", path.display()),
                ));
            }
        } else {
            replace(&path, &bytes)?;
        }
        Ok(id)
    }

    fn get<T: DeserializeOwned>(&self, dir: &str, id: &str) -> Result<T> {
        if !is_digest(id) {
            return Err(Error::new(
                "INVALID_REVISION",
                "Expected a lowercase SHA-256 digest",
            ));
        }
        let bytes = fs::read(self.path(dir).join(format!("{id}.json")))?;
        if digest(&bytes) != id {
            return Err(Error::new(
                "STORE_CORRUPT",
                format!("Digest mismatch for {id}"),
            ));
        }
        serde_json::from_slice(&bytes).map_err(Into::into)
    }

    pub(crate) fn manifest(&self, id: &str) -> Result<Revision> {
        let r: Revision = self.get("revisions", id)?;
        let type_index_valid = match r.format {
            1 | 2 | 4 if r.types.is_empty() => r.constructors.is_empty() && r.type_uses.is_empty(),
            3 | 4 => {
                !r.types.is_empty()
                    && r.type_uses.keys().eq(r.functions.keys())
                    && r.type_uses
                        .values()
                        .flatten()
                        .all(|id| r.types.contains_key(id))
                    && r.constructors.values().all(|id| r.types.contains_key(id))
            }
            _ => false,
        };
        let consistent = match (r.format, &r.calls) {
            (1, None) => true,
            (2..=4, Some(calls)) => {
                calls.keys().eq(r.functions.keys())
                    && calls
                        .values()
                        .flatten()
                        .all(|id| r.functions.contains_key(id))
            }
            (1..=4, _) => false,
            _ => {
                return Err(Error::new(
                    "FORMAT_UNSUPPORTED",
                    format!("Unknown revision format {}", r.format),
                ));
            }
        };
        let valid_protection = match &r.protection {
            Some(p) => r.format == 4 && is_digest(&p.trust_sha256) && is_digest(&p.receipt_sha256),
            None => r.format != 4,
        };
        if !consistent || !type_index_valid || !valid_protection {
            return Err(Error::new(
                "STORE_CORRUPT",
                "Revision has an inconsistent dependency index or protection anchor",
            ));
        }
        Ok(r)
    }

    pub(crate) fn load_records(&self, r: &Revision) -> Result<Program> {
        let modules = r
            .modules
            .iter()
            .map(|(id, h)| Ok((id.clone(), self.get::<Module>("entities", h)?)))
            .collect::<Result<_>>()?;
        let functions = r
            .functions
            .iter()
            .map(|(id, h)| Ok((id.clone(), self.get::<Function>("entities", h)?)))
            .collect::<Result<_>>()?;
        let types = r
            .types
            .iter()
            .map(|(id, h)| Ok((id.clone(), self.get::<SumType>("entities", h)?)))
            .collect::<Result<_>>()?;
        Ok(Program {
            modules,
            functions,
            types,
        })
    }

    pub fn load(&self, id: &str) -> Result<Program> {
        self.load_records(&self.manifest(id)?)
    }

    // Only called under the writer lock, after commit validation.
    fn publish(
        &self,
        parent: Option<&str>,
        program: &Program,
        calls: Calls,
        type_uses: Calls,
        protection: Option<Protection>,
    ) -> Result<String> {
        // Git omits empty directories when a committed store has no entity records.
        fs::create_dir_all(self.path("entities"))?;
        fs::create_dir_all(self.path("revisions"))?;
        let modules = program
            .modules
            .iter()
            .map(|(id, m)| Ok((id.clone(), self.put("entities", m)?)))
            .collect::<Result<_>>()?;
        let functions = program
            .functions
            .iter()
            .map(|(id, f)| Ok((id.clone(), self.put("entities", f)?)))
            .collect::<Result<_>>()?;
        let types = program
            .types
            .iter()
            .map(|(id, t)| Ok((id.clone(), self.put("entities", t)?)))
            .collect::<Result<BTreeMap<_, _>>>()?;
        let constructors = program
            .types
            .values()
            .flat_map(|t| t.cases.iter().map(|case| (case.id.clone(), t.id.clone())))
            .collect();
        let format = if protection.is_some() {
            4
        } else if types.is_empty() {
            2
        } else {
            3
        };
        let revision = self.put(
            "revisions",
            &Revision {
                format,
                protection,
                types,
                constructors,
                type_uses,
                parent: parent.map(str::to_owned),
                modules,
                functions,
                calls: Some(calls),
            },
        )?;
        replace(&self.path("HEAD"), format!("{revision}\n").as_bytes()).map_err(|error| {
            if error.code == "DIRECTORY_SYNC_FAILED" {
                Error::new("HEAD_DURABILITY_UNKNOWN", error.message)
                    .details(json!({"revision":revision,"published":true}))
            } else {
                error
            }
        })?;
        Ok(revision)
    }

    fn draft_path(&self, id: &str) -> Result<PathBuf> {
        let suffix = id.strip_prefix("tx-").unwrap_or("");
        if suffix.len() != 20 || !suffix.bytes().all(|b| b.is_ascii_alphanumeric()) {
            return Err(Error::new("INVALID_TX", "Malformed transaction ID"));
        }
        Ok(self.path("drafts").join(id))
    }

    pub fn begin(&self) -> Result<(String, String)> {
        let base = self.head()?;
        let program = self.load(&base)?;
        fs::create_dir_all(self.path("drafts"))?; // drafts are excluded from Git
        let mut file = Builder::new()
            .prefix("tx-")
            .rand_bytes(20)
            .tempfile_in(self.path("drafts"))?;
        file.write_all(&encode(&Draft {
            base: base.clone(),
            program,
        })?)?;
        file.as_file().sync_all()?;
        let (_, path) = file.keep().map_err(|e| e.error)?;
        Ok((
            path.file_name().unwrap().to_string_lossy().into_owned(),
            base,
        ))
    }

    pub fn draft(&self, id: &str) -> Result<Draft> {
        let bytes = fs::read(self.draft_path(id)?).map_err(|e| {
            if e.kind() == io::ErrorKind::NotFound {
                Error::new("TX_MISSING", "Unknown or closed transaction")
            } else {
                e.into()
            }
        })?;
        Ok(serde_json::from_slice(&bytes)?)
    }
    pub fn save(&self, id: &str, draft: &Draft) -> Result<()> {
        replace(&self.draft_path(id)?, &encode(draft)?)
    }
    pub fn rollback(&self, id: &str) -> Result<()> {
        fs::remove_file(self.draft_path(id)?).map_err(|e| {
            if e.kind() == io::ErrorKind::NotFound {
                Error::new("TX_MISSING", "Unknown or closed transaction")
            } else {
                e.into()
            }
        })
    }

    pub fn ensure_current(&self, base: &str) -> Result<()> {
        let current = self.head()?;
        if base != current {
            return Err(Error::new(
                "TX_CONFLICT",
                "The committed revision changed. Replay the edit in a fresh transaction.",
            )
            .details(json!({"base":base,"current":current})));
        }
        Ok(())
    }

    pub(crate) fn commit(
        &self,
        id: &str,
        draft: Draft,
        calls: Calls,
        type_uses: Calls,
    ) -> Result<String> {
        self.ensure_current(&draft.base)?;
        let base = self.manifest(&draft.base)?;
        let original = self.load_records(&base)?;
        let protection = match &base.protection {
            Some(anchor) => Some(self.recheck_protection(anchor, &original, &draft.program)?),
            None => None,
        };
        if original == draft.program {
            self.rollback(id)?;
            return Ok(draft.base);
        }
        let revision = self.publish(
            Some(&draft.base),
            &draft.program,
            calls,
            type_uses,
            protection,
        )?;
        // HEAD is authoritative once published. A leftover stale draft cannot overwrite it.
        let _ = self.rollback(id);
        Ok(revision)
    }
}
