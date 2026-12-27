"""Tests exercise public Retro source and the installed-language interface."""
from fractions import Fraction
from pathlib import Path
import random
import unittest

import retro
from retro_std.language import external

ROOT = Path(__file__).resolve().parents[1]


class StandardLibraryTests(unittest.TestCase):
    def test_native_algorithms(self):
        source = (ROOT / "retro_std/algorithms.retro").read_text(encoding="utf-8-sig")
        rng = random.Random(7)
        for n in (0, 1, 2, 15, 100):
            xs = [rng.randint(-7, 7) for _ in range(n)]
            program = source + "\nlet xs = list " + " ".join(map(str,xs))
            result = retro.parse(program + "\nlet sorted_xs = merge_sort $xs\nemit sorted_xs")
            self.assertEqual(external(result.outputs["sorted_xs"]), sorted(xs))
        result = retro.parse(source + "\nlet a = gcd -84 30\nlet b = gcd 0 0\nemit a b")
        self.assertEqual(result.outputs, {"a":6, "b":0})

    def test_examples_and_persistent_containers(self):
        data = retro.load_program(ROOT/"examples/collections.retro").outputs
        self.assertEqual(data["average"], Fraction(25,8))
        self.assertEqual((data["latest"],data["restored"],data["after_first"]), ("execute","plan","second"))
        self.assertEqual(list(data["pending"]), ["first","second","third"])
        self.assertTrue(data["open_at_13"])
        result = retro.parse("record R x\nlet a = R 2\nlet b = with $a x 3\nemit a b")
        self.assertEqual(external(result.outputs["a"])["fields"], {"x":2})
        self.assertEqual(external(result.outputs["b"])["fields"], {"x":3})

    def test_graph_composition(self):
        p = ROOT/"examples/graph-plan.retro"
        values = retro.load_program(p, values_only=True).outputs
        self.assertEqual(values["steps"], ("depot","hub","lab"))
        self.assertEqual(values["travel"], 5)
        self.assertEqual(retro.solve(retro.load_program(p), None, best=True).goal, "delivered")
        self.assertEqual(retro.parse("let v = div 1 3\nstart a\nwant a\nhorizon 0\nresource p $v half 1").pools["p"][0], 1/3)

    def test_errors_and_lazy_if(self):
        for body, reason in [
            ("let a = pop (stack)", "empty stack"),
            ("let a = front (queue)", "empty queue"),
            ("let a = $b\nlet b = $a", "cyclic value"),
            ("let a = top (queue)", "expected Stack"),
            ("let g = graph (list a) (list (edge a a 1))\nlet a = toposort $g", "acyclic"),
            ("let g = graph (list a b) (list)\nlet a = shortest $g a b", "no route"),
            ("let g = graph (list a) (list (edge a a -1))","nonnegative"),
        ]:
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, reason):
                retro.parse(body)
        self.assertEqual(retro.parse("let a = if (eq 1 1) 3 (div 1 0)\nemit a").outputs["a"], 3)
