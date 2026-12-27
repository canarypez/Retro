"""Parser and evaluator for Retro's pure expression layer. No host-language eval."""
from bisect import bisect_left
from dataclasses import dataclass
from fractions import Fraction
from functools import reduce
from heapq import merge
import operator
import re
import json
import math
from difflib import get_close_matches

from . import NoRoute, Graph, Queue, Route, Stack, bfs, graph, shortest, toposort


def expect(value, kind):
    if not isinstance(value, kind):
        raise ValueError(f"expected {kind.__name__}, got {type(value).__name__}")
    return value


def numeric(fn):
    def apply(a, b):
        return fn(expect(a, Fraction), expect(b, Fraction))
    return apply


def index(seq, i):
    expect(seq, tuple)
    expect(i, Fraction)
    if i.denominator != 1 or not 0 <= i < len(seq):
        raise ValueError("list index must be a nonnegative integer within bounds")
    return seq[int(i)]


def integer(n):
    if expect(n, Fraction).denominator != 1:
        raise ValueError("expected an integer")
    return int(n)


@dataclass(frozen=True)
class Record:
    name: str
    fields: tuple
    values: tuple

    def position(self, field):
        if field not in self.fields:
            raise ValueError(f"{self.name} has no field {field!r}")
        return self.fields.index(field)

    def updated(self, field, value):
        i = self.position(field)
        return Record(self.name, self.fields, self.values[:i] + (value,) + self.values[i+1:])


def length(value):
    if isinstance(value, Stack):
        return Fraction(value.size)
    if isinstance(value, Queue):
        return Fraction(value.front.size + value.back.size)
    return Fraction(len(expect(value, tuple)))


@dataclass(frozen=True)
class Option:
    present: bool
    value: object = None


def find_route(g, src, dst):
    try:
        return Option(True, shortest(g, src, dst))
    except NoRoute:
        return Option(False)


def unwrap(opt):
    if not expect(opt, Option).present:
        raise ValueError("cannot unwrap none")
    return opt.value


def equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, (tuple, Stack, Queue)):
        return length(a) == length(b) and all(equal(x, y) for x, y in zip(a, b))
    if isinstance(a, Record):
        return a.name == b.name and equal(a.values, b.values)
    if isinstance(a, Option):
        return a.present == b.present and equal(a.value, b.value)
    return a == b


OPS = {
    "list": lambda *items: tuple(items),
    "stack": lambda *items: reduce(Stack.push, items, Stack()),
    "queue": lambda *items: reduce(Queue.enqueue, items, Queue()),
    "push": lambda s, x: expect(s, Stack).push(x),
    "pop": lambda s: expect(s, Stack).pop(),
    "top": lambda s: expect(s, Stack).peek(),
    "enqueue": lambda q, x: expect(q, Queue).enqueue(x),
    "dequeue": lambda q: expect(q, Queue).dequeue(),
    "front": lambda q: expect(q, Queue).peek(),
    "length": length, "at": index,
    "sort": lambda xs: tuple(sorted(expect(xs, tuple))),
    "lower_bound": lambda xs, x: Fraction(bisect_left(expect(xs, tuple), x)),
    "concat": lambda a, b: expect(a, tuple) + expect(b, tuple),
    "take": lambda xs, n: expect(xs, tuple)[:integer(n)],
    "drop": lambda xs, n: expect(xs, tuple)[integer(n):],
    "merge_sorted": lambda xs, ys: tuple(merge(expect(xs, tuple), expect(ys, tuple))),
    "get": lambda obj, field: expect(obj, Record).values[obj.position(field)],
    "with": lambda obj, field, val: expect(obj, Record).updated(field, val),
    "abs": lambda n: abs(expect(n, Fraction)),
    "mod": lambda a, b: Fraction(integer(a) % integer(b)),
    "idiv": lambda a, b: Fraction(integer(a) // integer(b)),
    "add": numeric(operator.add), "sub": numeric(operator.sub),
    "mul": numeric(operator.mul), "div": numeric(operator.truediv),
    "lt": operator.lt, "eq": equal,
    "some": lambda x: Option(True, x), "none": lambda: Option(False),
    "is_some": lambda x: expect(x, Option).present, "unwrap": unwrap, "find_route": find_route,
    "graph": lambda vs, es: graph(expect(vs, tuple), expect(es, tuple)),
    "edge": lambda a, b, w: (a, b, w),
    "bfs": bfs, "shortest": shortest, "toposort": toposort,
    "cost": lambda route: expect(route, Route).cost,
    "path": lambda route: expect(route, Route).nodes,
}


def expression(tokens):
    """Outer parentheses are optional; nested calls use parentheses."""
    root = []
    stack = [root]
    for t in tokens:
        if t == "(":
            child = []
            stack[-1].append(child)
            stack.append(child)
        elif t == ")":
            if len(stack) == 1:
                raise ValueError("unexpected ')'")
            stack.pop()
        else:
            stack[-1].append(t)
    if len(stack) != 1 or not root:
        raise ValueError("incomplete expression")
    return root[0] if len(root) == 1 and isinstance(root[0], list) else root


@dataclass
class Values:
    outputs: dict


@dataclass(frozen=True)
class _Constant:
    value: Fraction | bool | str


@dataclass(frozen=True, eq=False)
class Closure:
    params: tuple
    body: list | _Constant
    captured: dict


@dataclass(frozen=True)
class FunctionRef:
    name: str


SPECIAL = {"if", "map", "filter", "fold", "sort_by", "lambda", "call"}
# Keep JSON strings intact while stripping comments and delimiting nested calls.
LEX = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*|[^\s()"#]+|[()]|"')


def _literal(expr):
    """Only scalar literals can be read without a scope or a legacy-name diagnostic."""
    if isinstance(expr, _Constant):
        return expr.value
    if not isinstance(expr, str) or expr.startswith(("$", "&")):
        return None
    if expr.startswith('"'):
        return json.loads(expr)
    try:
        return Fraction(expr)
    except (ValueError, ZeroDivisionError):
        return None


def external(value):
    if isinstance(value, FunctionRef):
        return {"function": value.name}
    if isinstance(value, Closure):
        return {"lambda": list(value.params)}
    if isinstance(value, Option):
        return {"some": external(value.value)} if value.present else {"none": True}
    if isinstance(value, Record):
        return {"type": value.name, "fields": {k: external(v) for k,v in zip(value.fields,value.values)}}
    if isinstance(value, Fraction):
        return value.numerator if value.denominator == 1 else str(value)
    if isinstance(value, (Stack, Queue, tuple)):
        return [external(x) for x in value]
    if isinstance(value, Route):
        return dict(path=external(value.nodes), cost=external(value.cost))
    if isinstance(value, Graph):
        return dict(vertices=external(value.vertices), edges=external(value.edges))
    return value


VALUE_TYPES = {
    Fraction: "number", bool: "bool", str: "text", tuple: "list", Stack: "stack",
    Queue: "queue", Graph: "graph", Route: "route", Option: "option",
    FunctionRef: "function", Closure: "function",
}
TYPE_NAMES = frozenset(VALUE_TYPES.values()) | {"integer", "any"}


def enforce_type(value, expected, location):
    if expected == "any":
        return
    if isinstance(value, Record):
        actual = value.name
    elif isinstance(value, Fraction) and value.denominator == 1:
        actual = "integer"
    else:
        actual = VALUE_TYPES[type(value)]
    if actual != expected and not (expected == "number" and actual == "integer"):
        raise ValueError(f"{location} requires {expected}, got {actual}")


class Library:
    def __init__(self):
        self.signatures = {}
        self.params = {}
        self.conversions = {}
        self.legacy_atom = False
        self.strict = False
        self.defs = {}
        self.functions = {}
        self.records = {}
        self.record_locations = {}
        self.cache = {}
        self.pending = set()
        self.emitted = []
        self.planning = []

    def collect(self, rows):
        for loc, raw in rows:
            body = raw.partition("#")[0]
            words = body.split()
            if not words:
                continue
            if words[0] == "signature":
                if (len(words) < 4 or words[-2] != "->" or
                        not all(token.isidentifier() for token in words[1:-2] + words[-1:])):
                    raise ValueError(f"{loc}: expected signature NAME [TYPE ...] -> RESULT")
                if words[1] in self.signatures:
                    raise ValueError(f"{loc}: duplicate signature for {words[1]!r}")
                self.signatures[words[1]] = loc, tuple(words[2:-2]), words[-1]
                continue
            if words[0] == "param":
                if len(words) != 3 or words[2] not in ("number", "integer", "text") or words[1] in self.params:
                    raise ValueError(f"{loc}: expected one param NAME number|integer|text declaration")
                self.params[words[1]] = loc, words[2]
                continue
            if words[0] == "names":
                if words != ["names", "strict"] or self.strict:
                    raise ValueError(f"{loc}: expected a single names strict declaration")
                self.strict = True
                continue
            if words[0] not in ("let", "fn", "record", "emit"):
                self.planning.append((loc, raw))
                continue
            try:
                if words[0] == "emit":
                    if len(words) < 2:
                        raise ValueError("expected emit NAME ...")
                    self.emitted.extend((loc, n) for n in words[1:])
                    continue
                head, sep, rhs = raw.partition("=") if words[0] != "record" else body.partition("=")
                kind, name, *params = head.split()
                if not all(re.fullmatch(r"[A-Za-z_]\w*", x) for x in [name,*params]):
                    raise ValueError("expected a name and '=' followed by an expression")
                if name in self.defs or name in self.functions or name in self.records or name in OPS or name in SPECIAL:
                    raise ValueError(f"duplicate or reserved name {name!r}")
                if kind == "record":
                    if sep or len(params) != len(set(params)):
                        raise ValueError("expected record NAME followed by distinct field names")
                    self.records[name] = tuple(params)
                    self.record_locations[name] = loc
                    continue
                if not sep:
                    raise ValueError("expected '=' before expression")
                tokens = []
                for match in LEX.finditer(rhs):
                    word = match[0]
                    if word.startswith("#"):
                        break
                    if word.strip():
                        if word.startswith('"'):
                            json.loads(word)
                        tokens.append(word)
                expr = expression(tokens)
                if kind == "let" and not params:
                    self.defs[name] = loc, expr
                elif kind == "fn" and len(params) == len(set(params)):
                    self.functions[name] = loc, params, expr
                else:
                    raise ValueError("invalid binding or repeated parameter")
            except ValueError as e:
                raise ValueError(f"{loc}: {e}") from e

    def fold_constants(self):
        """Fold checked scalar expressions once, including closed parts of function bodies."""
        count = 0

        def fold(expr):
            nonlocal count
            if not isinstance(expr, list) or not expr:
                return expr
            op, *args = expr
            if op == "if" and len(args) == 3:
                condition = fold(args[0])
                if isinstance(condition, _Constant) and type(condition.value) is bool:
                    branch = fold(args[1] if condition.value else args[2])
                    if isinstance(branch, str):
                        value = _literal(branch)
                        if value is None:
                            # A bare token has different meanings in callback and value positions.
                            return [op, condition, *args[1:]]
                        branch = _Constant(value)
                    count += 1
                    return branch
                return [op, condition, fold(args[1]), fold(args[2])]

            args = [fold(arg) for arg in args]
            if op in ("add", "sub", "mul", "div", "idiv", "mod", "abs", "eq", "lt"):
                values = [_literal(arg) for arg in args]
                if op in ("div", "idiv", "mod") and len(values) == 2 and values[1] == 0:
                    return [op, *args]
                if None not in values:
                    try:
                        result = OPS[op](*values)
                    except (TypeError, ValueError, ArithmeticError):
                        # Keep deferred errors at their original use site, including lazy arms.
                        return [op, *args]
                    count += 1
                    return _Constant(result)
            return [op, *args]

        for name, (loc, body) in self.defs.items():
            self.defs[name] = loc, fold(body)
        for name, (loc, params, body) in self.functions.items():
            self.functions[name] = loc, params, fold(body)
        return count

    def value(self, name):
        if name in self.cache:
            return self.cache[name]
        if name not in self.defs:
            raise ValueError(f"unknown value {name!r}")
        if name in self.pending:
            raise ValueError(f"cyclic value definition at {name!r}")
        loc, expr = self.defs[name]
        self.pending.add(name)
        try:
            self.cache[name] = self.eval(expr, {})
        except RecursionError as e:
            raise ValueError(f"{loc}: {name}: expression nesting exhausted the host stack; use fold for linear recursion") from e
        except (TypeError, ValueError, ArithmeticError) as e:
            raise ValueError(f"{loc}: {name}: {e}") from e
        finally:
            self.pending.remove(name)
        return self.cache[name]

    def invoke(self, target, args):
        if isinstance(target, Closure):
            if len(args) != len(target.params):
                raise ValueError(f"lambda expects {len(target.params)} arguments")
            return self.eval(target.body, {**target.captured, **dict(zip(target.params, args))})
        if isinstance(target, FunctionRef):
            return self.call(target.name, args)
        if isinstance(target, str) and not self.strict:
            return self.call(target, args)
        raise ValueError("expected a function value")

    def reference(self, name):
        if name not in OPS and name not in self.functions and name not in self.records:
            raise ValueError(f"unknown function {name!r}")
        return FunctionRef(name)

    def call(self, name, args):
        if name in self.records:
            fields = self.records[name]
            if len(fields) != len(args):
                raise ValueError(f"{name} expects {len(fields)} field values")
            return Record(name, fields, tuple(args))
        if name in OPS:
            return OPS[name](*args)
        if name in self.functions:
            loc, params, expr = self.functions[name]
            if len(params) != len(args):
                raise ValueError(f"{loc}: {name} expects {len(params)} arguments")
            signature = self.signatures.get(name)
            if signature:
                declaration, types, result_type = signature
                for param, value, kind in zip(params, args, types):
                    enforce_type(value, kind, f"{declaration}: {name} argument {param}")
            result = self.eval(expr, dict(zip(params, args)))
            if signature:
                enforce_type(result, result_type, f"{declaration}: {name} result")
            return result
        raise ValueError(f"unknown operation {name!r}")

    def eval(self, expr, local):
        if isinstance(expr, _Constant):
            return expr.value
        if isinstance(expr, str):
            if expr.startswith('"'):
                return json.loads(expr)
            if expr.startswith("&"):
                return self.reference(expr[1:])
            if expr.startswith("$"):
                name = expr[1:]
                return local[name] if name in local else self.value(name)
            try:
                return Fraction(expr)
            except ValueError:
                if self.strict:
                    close = get_close_matches(expr, list(OPS)+list(self.functions)+list(self.defs), n=1)
                    hint = f"; similar name: {close[0]}" if close else ""
                    raise ValueError(f"unbound atom {expr!r}; quote text or use $name or &function{hint}")
                self.legacy_atom = True
                return expr
        if not expr or not isinstance(expr[0], str):
            raise ValueError("expected an operation")
        op, *tail = expr
        if op == "lambda":
            if not tail or not isinstance(tail[-1], (list, _Constant)):
                raise ValueError("expected lambda PARAM ... (BODY)")
            params = tail[:-1]
            if any(not isinstance(p, str) or not re.fullmatch(r"[A-Za-z_]\w*", p) for p in params) or len(set(params)) != len(params):
                raise ValueError("invalid or duplicate lambda parameter")
            return Closure(tuple(params), tail[-1], dict(local))
        if op == "call":
            if not tail:
                raise ValueError("expected call FUNCTION [ARG ...]")
            return self.invoke(self.eval(tail[0], local), [self.eval(x, local) for x in tail[1:]])
        if op.startswith("$") and tail:
            target = self.eval(op, local)
            return self.invoke(target, [self.eval(x, local) for x in tail])
        if not tail and op not in OPS and op not in self.functions and op not in self.records:
            return self.eval(op, local)
        if op == "if":
            if len(tail) != 3:
                raise ValueError("expected if CONDITION THEN ELSE")
            return self.eval(tail[1] if expect(self.eval(tail[0], local), bool) else tail[2], local)
        if op in ("map", "filter", "fold", "sort_by"):
            if len(tail) != (3 if op == "fold" else 2):
                raise ValueError(f"invalid {op} arguments")
            arg = tail[0]
            if isinstance(arg, str) and not arg.startswith(("$","&")):
                target = self.reference(arg)
            else:
                target = self.eval(arg, local)
            if not isinstance(target, (FunctionRef, Closure)):
                if self.strict:
                    raise ValueError("expected a function value")
                target = self.reference(expect(target, str))
            seq = expect(self.eval(tail[-1], local), tuple)
            if op == "sort_by":
                return tuple(sorted(seq, key=lambda x: self.invoke(target, [x])))
            if op == "fold":
                return reduce(lambda acc, x: self.invoke(target, [acc,x]), seq, self.eval(tail[1], local))
            if op == "filter":
                return tuple(x for x in seq if expect(self.invoke(target,[x]), bool))
            return tuple(self.invoke(target,[x]) for x in seq)
        return self.call(op, [self.eval(x, local) for x in tail])

    def resolve(self):
        for name in self.defs:
            self.value(name)
        for name, (loc, kind) in self.params.items():
            value = self.value(name)
            valid = isinstance(value, str) if kind == "text" else isinstance(value, Fraction)
            if not valid or (kind == "integer" and value.denominator != 1):
                raise ValueError(f"{loc}: parameter {name} requires {kind}")
        outputs = {}
        for loc, name in self.emitted:
            if name not in self.defs:
                raise ValueError(f"{loc}: unknown emitted value {name!r}")
            outputs[name] = self.value(name)
        return Values(outputs)

    def substitute(self, loc, raw):
        words = raw.partition("#")[0].split()
        kind = words[0]
        ints = {"duration": (2,), "horizon": (1,), "window": (2, 3), "retries": (2,), "attempt": (4,)}
        result = []
        for i, token in enumerate(words):
            pool, sep, field = token.partition("=")
            ref = field if sep else pool
            if not ref.startswith("$"):
                result.append(token)
                continue
            name = ref[1:]
            expected = "text"
            if sep or (kind == "resource" and i in (2, 4)):
                expected = "resource quantity"
            elif i in ints.get(kind, ()):
                expected = "integer"
            elif (kind, i) in (("rule", 6), ("risk", 2), ("attempt", 6)):
                expected = "rational"
            try:
                value = self.value(name)
                if expected == "text":
                    if not isinstance(value, str) or not re.fullmatch(r"[^\s#=$]+", value):
                        raise ValueError("expected a single text identifier")
                else:
                    if not isinstance(value, Fraction):
                        raise ValueError(f"expected {expected}")
                    if expected == "integer" and value.denominator != 1:
                        raise ValueError("expected an integer")
                    if expected == "resource quantity":
                        converted = float(value)
                        if value < 0 or not math.isfinite(converted):
                            raise ValueError("expected a finite nonnegative resource quantity")
                        if Fraction(converted) != value:
                            self.conversions[name] = {"from": str(value), "to": converted,
                                                      "binary64": converted.hex()}
                result.append((pool + "=" if sep else "") + str(value))
            except (ValueError, OverflowError) as exc:
                raise ValueError(f"{loc}: {kind} parameter ${name} ({expected}): {exc}") from exc
        return " ".join(result)
