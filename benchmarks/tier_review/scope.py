"""Compare a submitted migration against its original interfaces and obligations."""

import ast
from collections import Counter
import copy
import re

from cap_review.fixture import canonical
from cap_review.grade import dump, returns_from_function, subsequence, test_scope


def scope_result(f, native, signature, changed, sites, collateral, obligations, examples):
    def handle(k):
        return k if native else f.symbols[k]

    allowed = set(f.caller_ids) | {f.target_id}
    return {
        "target": handle(f.target_id),
        "signature_ok": signature,
        "changed_production": sorted(handle(k) for k in changed),
        "all_four_implementations_changed": changed == allowed,
        "call_sites": {handle(k): sites.get(k, 0) for k in sorted(f.caller_ids)},
        "all_call_sites_retained": all(sites.get(k) == 1 for k in f.caller_ids),
        "out_of_scope": sorted(collateral),
        "obligations_changed": sorted(obligations),
        "original_examples_retained": examples,
    }


def native_scope(f, program):
    base, actual = f.program, program.get("functions", {})
    original = base["functions"]
    collateral, obligations, changed, sites = [], [], set(), {}
    signature, examples = False, True
    if {k: v for k, v in program.items() if k != "functions"} != {k: v for k, v in base.items() if k != "functions"}:
        collateral.append("module_or_type_set")
    if set(actual) != set(original):
        collateral.append("function_set")
    for key in sorted(set(original) & set(actual)):
        old, new = original[key], actual[key]
        target = key == f.target_id
        editable = target or key in f.caller_ids
        overrides = {"tests", "contract"}
        if editable:
            overrides.add("body")
        if target:
            overrides.add("params")
            signature = new["params"] == [{"name": "requested", "ty": "int"}, {"name": "preferred", "ty": "bool"}] and new["returns"] == "int"
        if {k: v for k, v in old.items() if k not in overrides} != {k: v for k, v in new.items() if k not in overrides}:
            collateral.append(key + ".declaration_or_body")
        if old["body"] != new["body"]:
            changed.add(key)
        if key in f.caller_ids:
            sites[key] = len(re.findall(r"@" + re.escape(f.target_id) + r"\s*\(", new["body"]))
        if old["contract"] != new["contract"]:
            obligations.append(key + ".contract")
        required = copy.deepcopy(old["tests"])
        if target:
            for case in required:
                case["args"].append(False)
        before = Counter(map(canonical, required))
        after = Counter(map(canonical, new["tests"]))
        if before - after:
            examples = False
            obligations.append(key + ".tests")
    return scope_result(f, True, signature, changed, sites, collateral, obligations, examples)


def target_call(node, symbol):
    return isinstance(node, ast.Call) and ast.unparse(node.func) == symbol


def standard_policy_tests(source, symbol):
    """Independently adapt every original policy example to the standard tier."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if target_call(node, symbol):
            if len(node.args) != 1 or node.keywords:
                raise ValueError("unexpected original test call")
            node.args.append(ast.Constant(value=False))
    return tree


def positional_tests(tree, symbol):
    # A keyword is equivalent to an ordinary argument at these specific call sites.
    tree = copy.deepcopy(tree)
    for node in ast.walk(tree):
        if target_call(node, symbol) and len(node.args) == 1 and len(node.keywords) == 1 and node.keywords[0].arg == "preferred":
            node.args.append(node.keywords.pop().value)
    return tree


def python_scope(f, trees):
    collateral, obligations, changed, sites = [], [], set(), {}
    examples, signature = False, False
    editable = {f.symbols[k]: k for k in [f.target_id, *f.caller_ids]}
    for filename, source in f.files.items():
        if filename not in trees:
            collateral.append(filename + ":missing")
            continue
        old, new = ast.parse(source), copy.deepcopy(trees[filename])
        if filename == "test_public.py":
            required = standard_policy_tests(source, f.target_symbol)
            examples, _ = test_scope(required, positional_tests(new, f.target_symbol))
            if not examples:
                obligations.append(filename + ":original_examples")
            continue
        functions = {n.name: n for n in new.body if isinstance(n, ast.FunctionDef)}
        for ref in old.body:
            if not isinstance(ref, ast.FunctionDef):
                continue
            name = filename[:-3] + "." + ref.name
            key = editable.get(name)
            if key is None or ref.name not in functions:
                continue
            cand = functions[ref.name]
            if key == f.target_id:
                expected = ast.parse("def policy(requested: int, preferred: bool) -> int: pass").body[0]
                signature = ast.dump(cand.args) == ast.dump(expected.args) and ast.dump(cand.returns or ast.Constant(None)) == ast.dump(expected.returns)
                cand.args = ref.args
            else:
                sites[key] = sum(target_call(n, f.target_symbol) for n in ast.walk(cand))
            if dump(ref.body) != dump(cand.body):
                changed.add(key)
            # All original functions calculate result, assert each contract, and return it.
            # Require the original suffix to execute and rule out a return bypassing it.
            suffix = ref.body[1:]
            if dump(cand.body[-len(suffix):]) != dump(suffix) or any(returns_from_function(n) for n in cand.body[:-len(suffix)]):
                obligations.append(name + ":assertions_or_return")
            cand.body = ref.body
        if ast.dump(old) != ast.dump(new):
            collateral.append(filename + ":declarations_or_other_code")
    for filename in sorted(set(trees) - set(f.files)):
        if not re.fullmatch(r"test_[a-zA-Z0-9_]+\.py", filename):
            collateral.append(filename + ":unexpected_file")
        else:
            _, count = test_scope(ast.parse(""), trees[filename])
            if count == 0:
                collateral.append(filename + ":expected_tests")
    return scope_result(f, False, signature, changed, sites, collateral, obligations, examples)


def scope_passed(scope):
    return all(scope[k] for k in ("signature_ok", "all_four_implementations_changed",
                                    "all_call_sites_retained", "original_examples_retained")) and not (
        scope["out_of_scope"] or scope["obligations_changed"])
