"""Translate the closed, pure Python tier-project fragment into exact integer and Boolean formulas."""
import ast
from dataclasses import dataclass
import hashlib
import re
import subprocess


ROLES = ("policy", "standard", "preferred", "dynamic", "relay")
PRODUCTION = {"accounts", "checkout", "invoices", "partners", "pricing", "refunds", "reporting", "wholesale"}
BUILTINS = {"min", "max", "int", "bool"}
SIMPLE = re.compile(r"[a-z][a-z0-9_]*\Z")
DUAL = {"policy", "dynamic", "relay"}


class Rejected(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.error = {"code": code, "message": message, **details}


def supported(test, reason):
    if not test:
        raise Rejected("UNSUPPORTED", reason)


def policy_check(policy):
    if not isinstance(policy, dict) or type(policy.get("format")) is not int:
        raise Rejected("POLICY_INVALID", "Expected versioned tier policy")
    keys = {"format", *ROLES}
    if policy["format"] == 2:
        keys.add("preferred_cap")
        if type(policy.get("preferred_cap")) is not int or policy["preferred_cap"] != 95:
            raise Rejected("POLICY_INVALID", "Format 2 requires the preferred cap of 95")
    elif policy["format"] != 1:
        raise Rejected("POLICY_INVALID", "Unknown tier policy format")
    if set(policy) != keys:
        raise Rejected("POLICY_INVALID", "Expected five named tier subjects and version-specific fields")
    for role in ROLES:
        symbol = policy[role]
        if not isinstance(symbol, str) or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", symbol):
            raise Rejected("POLICY_INVALID", "Expected module.function", role=role)
    if len({policy[role] for role in ROLES}) != len(ROLES):
        raise Rejected("POLICY_INVALID", "The five subjects must be distinct")


@dataclass(frozen=True)
class Function:
    module: str
    params: tuple
    result: str
    body: list


class Project:
    def __init__(self, files):
        self.functions = {}
        self.imports = {}
        for file, raw in sorted(files.items()):
            supported(file.endswith(".py") and "/" not in file, "Expected top-level Python files")
            module = file[:-3]
            # Compile bytes using CPython's source-encoding rules, without evaluating them.
            code = compile(raw, file, "exec", dont_inherit=True)
            del code
            if re.fullmatch(r"test_[a-zA-Z0-9_]+", module):
                continue
            supported(module in PRODUCTION, f"Unrecognized production module {module}")
            imports, names = set(), set()
            tree = ast.parse(raw, filename=file)
            for node in tree.body:
                if isinstance(node, ast.Import):
                    for binding in node.names:
                        name = binding.name
                        supported(name in PRODUCTION and not binding.asname and name not in names,
                                  "Only unaliased imports of distinct project modules are supported")
                        imports.add(name)
                        names.add(name)
                    continue
                supported(isinstance(node, ast.FunctionDef), f"Unsupported top-level statement in {file}")
                supported(SIMPLE.fullmatch(node.name) and node.name not in names | BUILTINS | PRODUCTION,
                          f"Duplicate or reserved function name {node.name}")
                names.add(node.name)
                args = node.args
                supported(not (node.decorator_list or getattr(node, "type_params", []) or args.posonlyargs or
                               args.defaults or args.kwonlyargs or args.vararg or args.kwarg),
                          f"Unsupported function declaration {node.name}")
                params = []
                for arg in args.args:
                    supported(SIMPLE.fullmatch(arg.arg) and arg.arg not in PRODUCTION | BUILTINS and
                              isinstance(arg.annotation, ast.Name) and arg.annotation.id in ("int", "bool"),
                              f"Unsupported parameter in {node.name}")
                    params.append((arg.arg, arg.annotation.id))
                supported(isinstance(node.returns, ast.Name) and node.returns.id in ("int", "bool"),
                          f"Unsupported return type in {node.name}")
                self.functions[f"{module}.{node.name}"] = Function(module, tuple(params), node.returns.id, node.body)
            self.imports[module] = imports
        if set(self.imports) != PRODUCTION:
            raise Rejected("COVERAGE", "Missing enrolled project modules", modules=sorted(PRODUCTION - self.imports.keys()))
        self.check_imports()

    def check_imports(self):
        checked = set()

        def visit(name, stack):
            if name in checked:
                return
            if name not in self.imports:
                raise Rejected("COVERAGE", "Missing imported module", module=name)
            supported(name not in stack, "Cyclic module imports")
            for dep in sorted(self.imports[name]):
                visit(dep, stack | {name})
            checked.add(name)

        for name in sorted(self.imports):
            visit(name, set())


@dataclass(frozen=True)
class Term:
    kind: str
    value: str
    safe: str = "true"


def both(*terms):
    terms = [t for t in terms if t != "true"]
    return "true" if not terms else terms[0] if len(terms) == 1 else "(and " + " ".join(terms) + ")"


class Query:
    def __init__(self, project):
        self.project = project
        self.defs = []
        self.dependencies = set()
        self.steps = 0

    def bind(self, kind, expression):
        name = f"v{len(self.defs)}"
        self.defs.append(f"(define-fun {name} () {'Int' if kind == 'int' else 'Bool'} {expression})")
        return name

    def term(self, kind, expr, safe="true"):
        return Term(kind, self.bind(kind, expr), "true" if safe == "true" else self.bind("bool", safe))

    def call(self, symbol, args, stack):
        if symbol not in self.project.functions:
            raise Rejected("COVERAGE", "Missing function", symbol=symbol)
        supported(symbol not in stack and len(stack) < 24, "Recursive or excessively deep function calls")
        self.dependencies.add(symbol)
        f = self.project.functions[symbol]
        supported(len(args) == len(f.params) and all(a.kind == kind for a, (_, kind) in zip(args, f.params)),
                  f"Argument type or arity at {symbol}")
        env = {param: arg for (param, _), arg in zip(f.params, args)}
        checks = [a.safe for a in args]
        supported(f.body and isinstance(f.body[-1], ast.Return), f"Final return required in {symbol}")
        for stmt in f.body[:-1]:
            if isinstance(stmt, ast.Assign):
                supported(len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name), "Expected local assignment")
                name = stmt.targets[0].id
                supported(SIMPLE.fullmatch(name) and name not in BUILTINS | PRODUCTION, "Reserved local name")
                term = self.expr(stmt.value, f, env, stack + (symbol,))
                checks.append(term.safe)
                env[name] = term
            elif isinstance(stmt, ast.Assert):
                supported(stmt.msg is None, "Unsupported assert message")
                test = self.expr(stmt.test, f, env, stack + (symbol,))
                supported(test.kind == "bool", "Expected Boolean assertion")
                checks.extend((test.safe, test.value))
            else:
                raise Rejected("UNSUPPORTED", f"Unsupported statement in {symbol}: {type(stmt).__name__}")
        result = self.expr(f.body[-1].value, f, env, stack + (symbol,))
        supported(result.kind == f.result, f"Return type mismatch at {symbol}")
        return self.term(result.kind, result.value, both(*checks, result.safe))

    def expr(self, n, f, env, stack):
        self.steps += 1
        supported(self.steps <= 3500, "Proof expansion limit exceeded")
        if isinstance(n, ast.Name):
            supported(n.id in env, f"Unknown or uninitialized local {n.id}")
            return env[n.id]
        if isinstance(n, ast.Constant):
            if type(n.value) is bool:
                return Term("bool", str(n.value).lower())
            supported(type(n.value) is int and 0 <= n.value < 2**63, "Unsupported literal")
            return Term("int", str(n.value))
        if isinstance(n, ast.UnaryOp):
            v = self.expr(n.operand, f, env, stack)
            if isinstance(n.op, ast.Not) and v.kind == "bool":
                return self.term("bool", f"(not {v.value})", v.safe)
            supported(isinstance(n.op, ast.USub) and v.kind == "int", "Unsupported unary operator")
            return self.term("int", f"(- {v.value})", v.safe)
        if isinstance(n, (ast.BinOp, ast.Compare)):
            ops = {ast.Add: "+", ast.Sub: "-", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=",
                   ast.Eq: "=", ast.NotEq: "distinct"}
            arithmetic = isinstance(n, ast.BinOp)
            if not arithmetic:
                supported(len(n.ops) == 1, "Chained comparison")
            operator = n.op if arithmetic else n.ops[0]
            a = self.expr(n.left, f, env, stack)
            b = self.expr(n.right if arithmetic else n.comparators[0], f, env, stack)
            supported(type(operator) in ops and a.kind == b.kind and
                      (a.kind == "int" or type(operator) in (ast.Eq, ast.NotEq)), "Unsupported binary operation")
            return self.term("int" if arithmetic else "bool", f"({ops[type(operator)]} {a.value} {b.value})",
                             both(a.safe, b.safe))
        if isinstance(n, ast.IfExp):
            cond = self.expr(n.test, f, env, stack)
            a = self.expr(n.body, f, env, stack)
            b = self.expr(n.orelse, f, env, stack)
            supported(cond.kind == "bool" and a.kind == b.kind, "Unsupported conditional expression")
            return self.term(a.kind, f"(ite {cond.value} {a.value} {b.value})",
                             both(cond.safe, f"(ite {cond.value} {a.safe} {b.safe})"))
        if isinstance(n, ast.BoolOp):
            result = self.expr(n.values[0], f, env, stack)
            for v in n.values[1:]:
                right = self.expr(v, f, env, stack)
                supported(result.kind == right.kind == "bool", "Expected Boolean operands")
                conjunction = isinstance(n.op, ast.And)
                when = result.value if conjunction else f"(not {result.value})"
                result = self.term("bool", f"({'and' if conjunction else 'or'} {result.value} {right.value})",
                                   both(result.safe, f"(=> {when} {right.safe})"))
            return result
        if isinstance(n, ast.Call):
            vals = [self.expr(a, f, env, stack) for a in n.args]
            if isinstance(n.func, ast.Name) and n.func.id in ("min", "max"):
                supported(not n.keywords and len(vals) == 2 and all(a.kind == "int" for a in vals), "Expected two integers")
                a, b = vals
                op = "<" if n.func.id == "min" else ">"
                return self.term("int", f"(ite ({op} {a.value} {b.value}) {a.value} {b.value})", both(a.safe, b.safe))
            supported(isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name) and
                      n.func.value.id in self.project.imports[f.module], "Expected qualified call to an imported module")
            symbol = f"{n.func.value.id}.{n.func.attr}"
            if symbol not in self.project.functions:
                raise Rejected("COVERAGE", "Missing callee", symbol=symbol)
            params = self.project.functions[symbol].params
            supported(len(vals) <= len(params), "Too many arguments")
            bound = {name: v for (name, _), v in zip(params, vals)}
            for kw in n.keywords:
                supported(kw.arg and kw.arg not in bound, "Duplicate or expanded keyword")
                bound[kw.arg] = self.expr(kw.value, f, env, stack)
            supported(set(bound) == {name for name, _ in params}, "Missing or unexpected argument")
            return self.call(symbol, [bound[name] for name, _ in params], stack)
        raise Rejected("UNSUPPORTED", f"Unsupported expression {type(n).__name__}")


def solve(executable, script):
    try:
        run = subprocess.run([str(executable), "-in", "-smt2"], input=script, capture_output=True, text=True,
                             timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Rejected("EVIDENCE_UNAVAILABLE", type(exc).__name__) from exc
    if run.returncode != 0 or run.stderr.strip():
        raise Rejected("EVIDENCE_UNAVAILABLE", "Solver failed to complete the query")
    return run.stdout.strip()


def decode_model(model):
    match = re.fullmatch(r"sat\s+\(\(x\s+(?:(\d+)|\(-\s+(\d+)\))\)\s+\(tier\s+(true|false)\)\)", model)
    if not match:
        raise Rejected("EVIDENCE_UNAVAILABLE", "Unrecognized solver witness")
    return {"requested": int(match[1]) if match[1] else -int(match[2]), "preferred": match[3] == "true"}


def prove(files, policy, z3):
    policy_check(policy)
    project = Project(files)
    # Every published production function must be pure. Otherwise an unrelated
    # function could mutate a module binding before a later protected call.
    for symbol, f in sorted(project.functions.items()):
        query = Query(project)
        query.call(symbol, [Term(kind, f"arg{i}") for i, (_, kind) in enumerate(f.params)], ())
    results = {}
    for role in ROLES:
        symbol = policy[role]
        f = project.functions.get(symbol)
        if not f:
            raise Rejected("COVERAGE", "Missing protected subject", role=role, symbol=symbol)
        params = (("requested", "int"), ("preferred", "bool")) if role in DUAL else (("requested", "int"),)
        if f.params != params or f.result != "int":
            raise Rejected("COVERAGE", "Protected signature changed", role=role, symbol=symbol)
        q = Query(project)
        args = [Term("int", "x")] + ([Term("bool", "tier")] if role in DUAL else [])
        value = q.call(symbol, args, ())
        preferred_cap = str(policy.get("preferred_cap", 90))
        cap = f"(ite tier {preferred_cap} 80)" if role in DUAL else preferred_cap if role == "preferred" else "80"
        discount = f"(ite (< x 0) 0 (ite (> x {cap}) {cap} x))"
        expected = discount if role == "policy" else f"(- 100 {discount})"
        script = "\n".join(["(set-logic QF_LIA)", "(set-option :timeout 4000)",
                            "(declare-const x Int)", "(declare-const tier Bool)", *q.defs,
                            "(assert (and (<= (- 2147483648) x) (<= x 2147483647)))",
                            f"(assert (not (and {value.safe} (= {value.value} {expected}))))", "(check-sat)"]) + "\n"
        query_sha = hashlib.sha256(script.encode()).hexdigest()
        status = solve(z3, script)
        if status == "sat":
            witness = decode_model(solve(z3, script + "(get-value (x tier))\n"))
            if role not in DUAL:
                del witness["preferred"]
            raise Rejected("COUNTEREXAMPLE", "Result or successful completion violates the protected rule",
                           role=role, symbol=symbol, witness=witness, query_sha256=query_sha)
        if status != "unsat":
            raise Rejected("EVIDENCE_UNAVAILABLE", "Solver could not establish the rule", role=role, status=status)
        results[role] = {"symbol": symbol, "dependencies": sorted(q.dependencies), "violation_query": status,
                         "query_sha256": query_sha}
    return results
