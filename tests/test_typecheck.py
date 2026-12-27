import unittest
from pathlib import Path
from unittest.mock import patch

import retro
from retro_std.language import Library, OPS
from retro_std.typecheck import BUILTINS, VARIADIC, check


ROOT = Path(__file__).resolve().parents[1]


def infer(source):
    library = Library()
    library.collect((f"demo.retro:{i}", line) for i, line in enumerate(source.splitlines(), 1))
    return check(library)


class StaticTypes(unittest.TestCase):
    def test_builtin_coverage_and_inference(self):
        self.assertEqual(set(BUILTINS) | VARIADIC, set(OPS))
        with patch.object(Library, "eval", side_effect=AssertionError):
            types = infer("""names strict
record Job name priority
fn increment n = lambda x (add $x $n)
let shift = increment 2
let job = Job "build" 1
let weight = call $shift (get $job "priority")
let name = get (with $job "name" "test") "name"
let positive = lt 0 $weight
let score = unwrap (some 2/3)
let jobs = queue $job
let first = front $jobs
let lengths = map &length (list (list 1) (list))
let pending = div 1 0""")
        self.assertEqual(types, dict(shift="function", job="Job", weight="integer", name="text",
                                     positive="bool", score="number", jobs="queue", first="Job",
                                     lengths="list", pending="number"))

    def test_dead_code_and_references(self):
        cases = [
            ("fn bad x = add 3", "add expects 2"),
            ('fn bad x = if (eq 1 1) 0 (add 2 "a")', "argument 2 expects number"),
            ('let x = if (eq 1 1) "zero" 0', "branches disagree"),
            ("fn bad x = if 1 2 3", "condition expects bool"),
            ("fn bad x = filter &abs (list 1)", "callback expects bool"),
            ("let x = map &add (list)", "add expects 2"),
            ("let x = call (lambda a (abs $a)) 1 2", "lambda expects 1"),
            ("let x = &missing", "unknown function"),
            ("let x = $missing", "unknown value"),
            ("let x = $y\nlet y = $x", "cyclic value"),
            ("emit absent", "unknown emitted value"),
            ("let x = top (queue)", "expects stack"),
            ("let x = at (list 1) 1/2", "expects integer"),
            ('let x = lt "three" 3', "cannot order"),
            ("let x = graph (list 1) (list)", "vertices expects text"),
            ("record R a\nfn bad x = get (R $x) missing", "has no field"),
            ("let x = graph (list) (list)\nparam x number", "parameter x expects number"),
        ]
        for source, error in cases:
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, f"demo.retro:[12]:.*{error}"):
                infer(source)

    def test_signature_preflight_and_use(self):
        for source, reason in [
            ("signature f -> number", "unknown function"),
            ("signature f obj -> text\nfn f x = $x", "unknown type"),
            ("record number x\nsignature f number -> number\nfn f x = $x", "conflicts"),
            ("signature f -> number\nfn f x = $x", "arity"),
            ("signature f text -> number\nfn f x = abs $x", "argument 1 expects number"),
            ("signature f number -> bool\nfn f x = $x", "return value expects bool"),
            ("signature f text -> text\nfn f x = $x\nlet y = call &f 1", "argument x expects text"),
            ("signature f integer -> integer\nfn f x = $x\nlet y = f 1/2", "argument x expects integer"),
            ("record Job key\nsignature f Job -> text\nfn f j = get $j bad", "has no field"),
        ]:
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, reason):
                retro.parse(source)
        source = """signature sum_to integer -> integer
fn sum_to n = if (eq $n 0) 0 (add $n (sum_to (sub $n 1)))
let total = sum_to 5
emit total"""
        report = {}
        self.assertEqual(retro.parse(source, type_info=report).outputs["total"], 15)
        self.assertEqual(report["values"]["total"], "integer")

    def test_opt_in_keeps_lazy_evaluation_and_legacy_code(self):
        source = 'let a = if (eq 1 1) 3 (abs "unreachable")\nemit a'
        self.assertEqual(retro.parse(source).outputs["a"], 3)
        with self.assertRaisesRegex(ValueError, "expects number"):
            retro.parse(source, type_info={})
        same_type = "let x = if (eq 1 1) 3 (div 1 0)\nemit x"
        self.assertEqual(retro.parse(same_type, type_info={}).outputs["x"], 3)
        self.assertEqual(infer("fn apply f x = $f $x\nlet y = apply abs -3")["y"], "integer")

    def test_existing_modules(self):
        for filename in ("collections", "graph-plan", "release-pipeline"):
            path = ROOT / "examples" / (filename + ".retro")
            info = {}
            self.assertEqual(retro.load_program(path, type_info=info), retro.load_program(path))
            self.assertTrue(info["values"])
