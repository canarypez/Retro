from fractions import Fraction
from pathlib import Path
import unittest

import retro


class PipelineTests(unittest.TestCase):
    def test_strict_and_quoted(self):
        with self.assertRaisesRegex(ValueError, "unbound atom 'srot'"):
            retro.parse("names strict\nlet x = srot")
        source = 'names strict\nlet x = "# note (1)" # comment\nemit x'
        self.assertEqual(retro.parse(source).outputs["x"], "# note (1)")
        self.assertEqual(retro.parse("let x = srot\nemit x").outputs["x"], "srot")

    def test_escaped_closure_and_stable_sort(self):
        source = ("names strict\nfn offset n = lambda x (add $n $x)\nlet f = offset 4\n"
                  "let a = map $f (list 1 2)\nlet b = sort_by &abs (list -2 1 2)\n"
                  "let c = fold (lambda a b (sub $a $b)) 10 (list 1 2)\nemit a b c")
        self.assertEqual(retro.parse(source).outputs, {"a":(5,6), "b":(1,-2,2), "c":7})

    def test_pipeline_boundaries(self):
        source = (Path(__file__).resolve().parents[1]/"examples/release-pipeline.retro").read_text()
        for tx, expected in [(source,Fraction(63,64)),
                             (source.replace("retries index 2","retries index 0"),Fraction(3,4)),
                             (source.replace("5 by","4 by"),Fraction(15,16)),
                             (source.replace("call $provision 8","call $provision 0"),0)]:
            nodes = []
            self.assertEqual(retro.policy(retro.parse(tx), nodes_out=nodes)[0], (expected,))
            for node in nodes:
                if node.get("action","").startswith("release@"):
                    self.assertEqual(node["state"], "fifo:publish")

    def test_fifo_duplicate_prerequisites(self):
        source = ("let q = queue end a a\nworklist $q\nhorizon 3 by\ndepends end on a\n"
                  "attempt step a duration 1 success 1\nattempt finish end duration 1 success 1")
        nodes = []
        retro.policy(retro.parse(source),nodes_out=nodes)
        self.assertEqual([n["state"] for n in nodes], ["fifo:end,a,a","fifo:end,a","fifo:end","done"])
        for bad, msg in [("depends a on end","cycle"), ("retries absent 0","unknown worklist"),
                         ("depends a on absent","unknown worklist"), ("retries a -1","invalid")]:
            with self.assertRaisesRegex(ValueError,msg):
                retro.parse(source+"\n"+bad)

    def test_choose_changes_feasibility(self):
        source = ("let q = queue a b\nworklist $q\nhorizon 2 by\nresource p 4 half 1\n"
                  "attempt first a duration 1 success 1 p=2\nattempt second b duration 1 success 1 p=0")
        # Paying late is possible with initial 4, but initial 3 only funds a first.
        source = source.replace("queue a b","queue b a").replace("p 4 half","p 3 half")
        self.assertEqual(retro.policy(retro.parse(source),score_only=True),(0,))
        self.assertEqual(retro.policy(retro.parse(source+"\nschedule choose"),score_only=True),(1,))
