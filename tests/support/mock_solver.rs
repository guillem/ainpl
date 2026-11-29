use std::{
    fs,
    os::unix::fs::symlink,
    path::{Path, PathBuf},
};

pub fn install(directory: &Path, body: &str) -> PathBuf {
    // Only the response file is ever opened for writing. A concurrent subprocess can
    // inherit a writable descriptor during fork without making the executable busy.
    let path = directory.join("mock-z3");
    if !path.exists() {
        symlink(
            Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/support/mock-z3"),
            &path,
        )
        .unwrap();
    }
    fs::write(directory.join("mock-z3.body"), body).unwrap();
    path
}
