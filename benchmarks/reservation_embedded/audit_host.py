"""Run the ordinary service with an empty PATH and observe its native library loads.

This wrapper runs only during the embedded correctness probe. Its audit log
is written on shutdown alongside the disposable database.
"""
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile


SERVICE = Path(__file__).resolve().parents[2] / "examples/reservations/service.py"


def main():
    database = Path(sys.argv[sys.argv.index("--db") + 1])
    log = {"pid": os.getpid(), "blocked_launch_events": [], "native_libraries": []}
    launches = {"subprocess.Popen", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
                "os.exec", "os.system", "_posixsubprocess.fork_exec"}

    def audit(name, args):
        if name in launches:
            log["blocked_launch_events"].append(name)
            raise RuntimeError(f"unexpected process launch in embedded host: {name}")
        if name == "ctypes.dlopen" and args and args[0]:
            log["native_libraries"].append(Path(os.fsdecode(args[0])).name)

    with tempfile.TemporaryDirectory(dir=database.parent) as empty:
        os.environ["PATH"] = empty
        log["node_on_path"] = shutil.which("node")
        sys.addaudithook(audit)
        sys.path[0] = str(SERVICE.parent)
        try:
            runpy.run_path(str(SERVICE), run_name="__main__")
        finally:
            database.with_suffix(".audit.json").write_text(json.dumps(log) + "\n")


if __name__ == "__main__":
    main()
