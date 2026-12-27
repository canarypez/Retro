"""Gradual checking of pure expressions. This pass never evaluates user code."""
from dataclasses import dataclass
from fractions import Fraction
import json
import re

from .language import OPS, TYPE_NAMES


@dataclass(frozen=True)
class _Type:
    kind: str
    item: object = None
    fields: tuple = ()
    literal: object = None


@dataclass(frozen=True, eq=False)
class _Lambda:
    params: tuple
    body: list
    captured: dict


ANY = _Type("any")
INTEGER = _Type("integer")
NUMBER = _Type("number")
TEXT = _Type("text")
NUMERIC = {"integer", "number"}
VARIADIC = {"list", "queue", "stack"}

# Each entry describes positional parameters and the default result. Operations
# that preserve a more specific item, record or integer type refine it below.
BUILTINS = {
    "push": ("stack any", "stack"), "pop": ("stack", "stack"), "top": ("stack", "any"),
    "enqueue": ("queue any", "queue"), "dequeue": ("queue", "queue"), "front": ("queue", "any"),
    "length": ("list|stack|queue", "integer"), "at": ("list integer", "any"),
    "sort": ("list", "list"), "lower_bound": ("list any", "integer"),
    "concat": ("list list", "list"), "merge_sorted": ("list list", "list"),
    "take": ("list integer", "list"), "drop": ("list integer", "list"),
    "get": ("record text", "any"), "with": ("record text any", "record"),
    "add": ("number number", "number"), "sub": ("number number", "number"),
    "mul": ("number number", "number"), "div": ("number number", "number"),
    "mod": ("integer integer", "integer"), "idiv": ("integer integer", "integer"),
    "abs": ("number", "number"), "lt": ("any any", "bool"), "eq": ("any any", "bool"),
    "some": ("any", "option"), "none": ("", "option"),
    "is_some": ("option", "bool"), "unwrap": ("option", "any"),
    "graph": ("list list", "graph"), "edge": ("text text number", "list"),
    "bfs": ("graph text", "list"), "toposort": ("graph", "list"),
    "shortest": ("graph text text", "route"), "find_route": ("graph text text", "option"),
    "cost": ("route", "number"), "path": ("route", "list"),
}


def _arity(name, args, count):
    if len(args) != count:
        raise ValueError(f"{name} expects {count} arguments, got {len(args)}")


def _expect(actual, expected, where):
    if actual == ANY or expected == "any" or actual.kind in expected.split("|"):
        return
    if expected == "number" and actual.kind == "integer":
        return
    # Some rational computations (including div and route cost) can be integral.
    if expected == "integer" and actual.kind == "number" and actual.literal is None:
        return
    raise ValueError(f"{where} expects {expected}, got {actual.kind}")


def _join(left, right):
    if left == right:
        return left
    if left.kind == right.kind:
        return _Type(left.kind)
    if {left.kind, right.kind} <= NUMERIC:
        return NUMBER
    return ANY


def _elements(items):
    if not items:
        return ANY
    result = items[0]
    for item in items[1:]:
        result = _join(result, item)
    return result


class _Checker:
    def __init__(self, library):
        self.library = library
        self.values = {}
        self.pending = set()
        self.calls = {}
        self.active = set()

    def run(self):
        lib = self.library
        for name in lib.records:
            if name in TYPE_NAMES:
                raise ValueError(f"{lib.record_locations[name]}: record {name!r} conflicts with a built-in type")
        for name, (loc, args, result) in lib.signatures.items():
            if name not in lib.functions:
                raise ValueError(f"{loc}: signature for unknown function {name!r}")
            if len(args) != len(lib.functions[name][1]):
                raise ValueError(f"{loc}: signature arity disagrees with function {name!r}")
            for kind in (*args, result):
                if kind not in TYPE_NAMES and kind not in lib.records:
                    raise ValueError(f"{loc}: unknown type {kind!r}")

        for name, (_, params, _) in lib.functions.items():
            signature = lib.signatures.get(name)
            args = [_Type(t) for t in signature[1]] if signature else [ANY] * len(params)
            self.call(name, args)
        for name in lib.defs:
            self.value(name)
        for name, (loc, expected) in lib.params.items():
            if name not in lib.defs:
                raise ValueError(f"{loc}: unknown parameter value {name!r}")
            _expect(self.values[name], expected, f"{loc}: parameter {name}")
        for loc, name in lib.emitted:
            if name not in lib.defs:
                raise ValueError(f"{loc}: unknown emitted value {name!r}")
        return {name: self.values[name].kind for name in lib.defs}

    def value(self, name):
        if name in self.values:
            return self.values[name]
        if name not in self.library.defs:
            raise ValueError(f"unknown value {name!r}")
        if name in self.pending:
            raise ValueError(f"cyclic value definition at {name!r}")
        loc, expr = self.library.defs[name]
        self.pending.add(name)
        try:
            self.values[name] = self.expression(expr, {})
            return self.values[name]
        except ValueError as exc:
            raise ValueError(f"{loc}: {name}: {exc}") from exc
        finally:
            self.pending.remove(name)

    def reference(self, name):
        self.library.reference(name)
        return _Type("function", literal=name)

    def atom(self, token, local):
        if token.startswith("$"):
            name = token[1:]
            return local[name] if name in local else self.value(name)
        if token.startswith("&"):
            return self.reference(token[1:])
        if token.startswith('"'):
            return _Type("text", literal=json.loads(token))
        try:
            value = Fraction(token)
        except ZeroDivisionError as exc:
            raise ValueError(f"invalid rational {token!r}") from exc
        except ValueError:
            if self.library.strict:
                raise ValueError(f"unbound atom {token!r}; quote text or use $name or &function")
            return _Type("text", literal=token)
        return INTEGER if value.denominator == 1 else _Type("number", literal=value)

    def invoke(self, target, args):
        if target.kind == "text" and not self.library.strict:
            if target.literal is None:
                return ANY
            target = self.reference(target.literal)
        _expect(target, "function", "call")
        fn = target.literal
        if isinstance(fn, _Lambda):
            _arity("lambda", args, len(fn.params))
            return self.expression(fn.body, {**fn.captured, **dict(zip(fn.params, args))})
        if fn is None:
            return ANY
        return self.call(fn, args)

    def expression(self, expr, local):
        if isinstance(expr, str):
            return self.atom(expr, local)
        if not expr or not isinstance(expr[0], str):
            raise ValueError("expected an operation")
        op, *tail = expr
        if op == "lambda":
            if not tail or not isinstance(tail[-1], list):
                raise ValueError("expected lambda PARAM ... (BODY)")
            params = tail[:-1]
            if any(not isinstance(p, str) or not re.fullmatch(r"[A-Za-z_]\w*", p) for p in params):
                raise ValueError("invalid lambda parameter")
            if len(set(params)) != len(params):
                raise ValueError("duplicate lambda parameter")
            self.expression(tail[-1], {**local, **dict.fromkeys(params, ANY)})
            return _Type("function", literal=_Lambda(tuple(params), tail[-1], local))
        if op == "call" or (op.startswith("$") and tail):
            if not tail:
                raise ValueError("expected call FUNCTION [ARG ...]")
            target = self.expression(tail.pop(0) if op == "call" else op, local)
            return self.invoke(target, [self.expression(x, local) for x in tail])
        if op == "if":
            _arity(op, tail, 3)
            _expect(self.expression(tail[0], local), "bool", "if condition")
            yes, no = (self.expression(x, local) for x in tail[1:])
            result = _join(yes, no)
            if result == ANY and ANY not in (yes, no):
                raise ValueError(f"if branches disagree: {yes.kind} and {no.kind}")
            return result
        if op in ("map", "filter", "sort_by", "fold"):
            _arity(op, tail, 3 if op == "fold" else 2)
            fn = tail[0]
            if isinstance(fn, str) and not fn.startswith(("$", "&")):
                target = self.reference(fn)
            else:
                target = self.expression(fn, local)
            sequence = self.expression(tail[-1], local)
            _expect(sequence, "list", op)
            item = sequence.item or ANY
            if op == "fold":
                initial = self.expression(tail[1], local)
                return _join(initial, self.invoke(target, [initial, item]))
            result = self.invoke(target, [item])
            if op == "filter":
                _expect(result, "bool", "filter callback")
            return _Type("list", result if op == "map" else item)
        if not tail and op not in OPS and op not in self.library.records and op not in self.library.functions:
            return self.atom(op, local)
        return self.call(op, [self.expression(x, local) for x in tail])

    def call(self, name, args):
        if name in self.library.records:
            _arity(name, args, len(self.library.records[name]))
            return _Type(name, fields=tuple(args))
        if name in OPS:
            return self.builtin(name, args)
        if name not in self.library.functions:
            raise ValueError(f"unknown operation {name!r}")
        loc, params, body = self.library.functions[name]
        _arity(name, args, len(params))
        signature = self.library.signatures.get(name)
        if signature:
            for param, actual, expected in zip(params, args, signature[1]):
                _expect(actual, expected, f"{name} argument {param}")
        if name in self.active:
            return _Type(signature[2]) if signature else ANY
        key = (name, tuple(args))
        if key not in self.calls:
            self.active.add(name)
            try:
                result = self.expression(body, dict(zip(params, args)))
                if signature:
                    _expect(result, signature[2], "return value")
                    if result == ANY or signature[2] == "integer":
                        result = _Type(signature[2])
                self.calls[key] = result
            except ValueError as exc:
                raise ValueError(f"{loc}: {name}: {exc}") from exc
            finally:
                self.active.remove(name)
        return self.calls[key]

    def builtin(self, name, args):
        if name in VARIADIC:
            return _Type(name, _elements(args))
        parameters, result = BUILTINS[name]
        expected = parameters.split()
        _arity(name, args, len(expected))
        for i, (actual, kind) in enumerate(zip(args, expected), 1):
            if kind == "record" and actual.kind in self.library.records:
                continue
            _expect(actual, kind, f"{name} argument {i}")
        if name == "lt" and ANY not in args:
            kinds = {a.kind for a in args}
            if not (kinds <= NUMERIC | {"bool"} or kinds == {"text"} or kinds == {"list"}):
                raise ValueError(f"lt cannot order {args[0].kind} and {args[1].kind}")
        if name == "graph":
            _expect(args[0].item or ANY, "text", "graph vertices")
            _expect(args[1].item or ANY, "list", "graph edges")
        if name in ("add", "sub", "mul", "abs") and all(a.kind == "integer" for a in args):
            return INTEGER
        if name in ("get", "with"):
            record, field = args[:2]
            if record == ANY:
                return ANY
            fields = self.library.records[record.kind]
            if field.literal is None:
                return ANY if name == "get" else _Type(record.kind)
            if field.literal not in fields:
                raise ValueError(f"{record.kind} has no field {field.literal!r}")
            index = fields.index(field.literal)
            values = list(record.fields or [ANY] * len(fields))
            if name == "get":
                return values[index]
            values[index] = args[2]
            return _Type(record.kind, fields=tuple(values))
        if name in ("top", "front", "at", "unwrap"):
            return args[0].item or ANY
        if name in ("push", "enqueue"):
            item = args[0].item or ANY
            return _Type(result, _join(item, args[1]))
        if name in ("sort", "pop", "dequeue", "take", "drop"):
            return _Type(result, args[0].item)
        if name in ("concat", "merge_sorted"):
            return _Type("list", _join(args[0].item or ANY, args[1].item or ANY))
        if name == "some":
            return _Type("option", args[0])
        if name == "find_route":
            return _Type("option", _Type("route"))
        if name in ("bfs", "toposort", "path"):
            return _Type("list", TEXT)
        return _Type(result)


def check(library):
    """Check all definitions after collection, returning inferred let types."""
    try:
        return _Checker(library).run()
    except RecursionError as exc:
        raise ValueError("expression nesting exhausted the static checker's stack") from exc
