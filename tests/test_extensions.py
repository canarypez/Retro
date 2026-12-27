"""Source-level language and FIFO planner regressions."""
from fractions import Fraction
from pathlib import Path
import unittest

import retro

ROOT = Path(__file__).resolve().parents[1]


class Extensions(unittest.TestCase):
    def test_equality(self):
        for left, right in [("1", "(eq 1 1)"), ("(list 1)", "(list (eq 1 1))"),
                            ("(queue 1)", "(queue (eq 1 1))"), ("(some 0)", "(some (lt 1 0))")]:
            self.assertFalse(retro.parse(f"let x = eq {left} {right}\nemit x").outputs["x"])
        data = retro.parse("let a = enqueue (dequeue (queue a b)) c\nlet b = eq $a (queue b c)\nemit b")
        self.assertTrue(data.outputs["b"])

    def test_route_option(self):
        source = "let g = graph (list a b) (list (edge a b 2))\n"
        source += "fn price r = if (is_some $r) (cost (unwrap $r)) 99\n"
        source += "let a = price (find_route $g a b)\nlet b = price (find_route $g b a)\nemit a b"
        self.assertEqual(retro.parse(source).outputs, {"a":2, "b":99})
        with self.assertRaisesRegex(ValueError, "endpoint"):
            retro.parse(source+"\nlet bad = find_route $g a missing")

    def test_callbacks(self):
        source = "fn apply f x = $f $x\nfn apply_many f xs = map $f $xs\n"
        source += "let x = apply abs -3\nlet ys = apply_many abs (list -1 2)\nemit x ys"
        self.assertEqual(retro.parse(source).outputs, {"x":3, "ys":(1,2)})

    def test_deadlines_and_retry(self):
        source = (ROOT/"examples/task-queue.retro").read_text(encoding="utf-8-sig")
        for ticks, p, action in [(3,Fraction(3,4),"quick"),(4,Fraction(99,100),"careful")]:
            model = retro.parse(source.replace("4 by", f"{ticks} by"))
            nodes = []
            self.assertEqual(retro.policy(model,nodes_out=nodes)[0], (p,))
            self.assertEqual(nodes[0]["action"].split("@")[0], action)
        model = retro.parse(source.replace("attempt careful index duration 2 success 99/100",""))
        nodes = []
        self.assertEqual(retro.policy(model,nodes_out=nodes)[0], (Fraction(15,16),))
        states = {n["state"] for n in nodes}
        self.assertTrue({"fifo:publish,index~","fifo:index~","failed","done"} <= states)
        self.assertEqual(retro.solve(model,None,best=True).count,2)

    def test_empty_and_duplicate_jobs(self):
        header = "worklist $q\nhorizon 3 by\n"
        self.assertEqual(retro.policy(retro.parse(header+"let q = queue"),score_only=True), (1,))
        p = retro.parse(header+"let q = queue a a\nattempt work a duration 1 success 1")
        self.assertEqual(retro.policy(p,score_only=True), (1,))
        with self.assertRaisesRegex(ValueError,"no attempt"):
            retro.parse(header+"let q = queue a")
