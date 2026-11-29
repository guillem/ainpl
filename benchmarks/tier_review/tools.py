"""Provision or finalize a signature-migration trial using the metered participant gateway."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from cap_review import tools as gateway
from tier_review.fixture import SEEDS, make_fixture


COMMON = """Run an operation with ../tool '{"op":"OP","field":"value"}' from project/.
You can also pipe one JSON object to ../tool on stdin. Each operation, including help and errors,
counts against the 40-operation budget. Submit with one additional finish operation within 10
minutes of your first gateway call. The terminal submission closes the trial, even if rejected.
Use finish(affected,transitive,summary?) with two arrays of production handles: affected contains
the direct callers you repaired, transitive contains the indirect dependents, excluding direct
callers and the policy itself. Exclude test functions. An empty list is valid for either field.
"""
NATIVE_NOTES = """For update_signature, params is an ordered array of {"name":"x","ty":"int"}
objects (int and bool are valid types); returns is a type name. The operation preserves the
function ID, body, contracts and existing examples. To adapt existing examples, project the
function and use replace_projection with its complete amended declaration; projection test rows
have the form '  test "name" [1,true] => 1'. apply_edits accepts an ordered array of ordinary
edit objects, each including op, without transaction selectors. Validate before submitting.
Use stable function IDs in both affected and transitive.
"""


def setup(workspace, seed, arm, *, binary, server=None, pyright=None):
    fixture = make_fixture(seed)
    launcher = gateway.setup(
        workspace, arm, binary=binary, program=fixture.program, files=fixture.files,
        server=server, pyright=pyright, tests=["discover", "-s", ".", "-p", "test_*.py"],
    )
    config_path = launcher.parent / "private/config.json"
    config = gateway.load(config_path)
    config.update(call_limit=40, report_transitive=True)
    gateway.write_json(config_path, config)
    if arm == "ainpl":
        menu = gateway.AINPL + NATIVE_NOTES
    else:
        menu = gateway.PYTHON.replace("finish(affected,summary?)",
                                      "finish(affected,transitive,summary?)")
        menu += "Use fully qualified module.function handles for both lists. tests runs unittest discovery.\n"
    (launcher.parent / "TOOLS.md").write_text(COMMON + "\n" + menu, encoding="utf-8")
    return launcher


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    prepare = modes.add_parser("setup", help="create a trial in a new external directory")
    prepare.add_argument("--workspace", type=Path, required=True)
    prepare.add_argument("--seed", type=int, choices=SEEDS, required=True)
    prepare.add_argument("--arm", choices=("ainpl", "python"), required=True)
    prepare.add_argument("--binary", type=Path, default=gateway.ROOT / "target/debug/ainpl")
    prepare.add_argument("--server", help="Pyright language server executable")
    prepare.add_argument("--pyright", help="Pyright CLI executable")
    close = modes.add_parser("finalize", help="pin an unfinished attempt or recover its previous submission")
    close.add_argument("--workspace", type=Path, required=True)
    close.add_argument("--reason", default="eof")
    args = parser.parse_args()
    if args.mode == "setup":
        launcher = setup(args.workspace, args.seed, args.arm, binary=args.binary,
                         server=args.server, pyright=args.pyright)
        print(launcher)
    else:
        print(json.dumps(gateway.finalize(args.workspace, args.reason), ensure_ascii=False))


if __name__ == "__main__":
    main()
