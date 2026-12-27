import json
import math
from pathlib import Path
import subprocess
import sys
import unittest
from fractions import Fraction

import retro
from retro_query import compile_frontier

ROOT = Path(__file__).resolve().parents[1]


class Queries(unittest.TestCase):
    def test_bounds_against_point_solver(self):
        program = retro.load_program(ROOT/"station-relay.retro")
        exact = compile_frontier(program)
        approx = compile_frontier(program, epsilon=0.2)
        for coords, p in exact.points:
            x,y = coords
            for a,b in [(x,y),(max(0,math.nextafter(x,0)),y),(x,max(0,math.nextafter(y,0)))]:
                balances = dict(zip(exact.resources,(a,b)))
                program = program._replace(pools={k:(v,program.pools[k][1]) for k,v in balances.items()})
                score = retro.policy(program, engine="point", score_only=True)[0]
                self.assertEqual(exact.bounds(balances), (score,score))
                lo,hi = approx.bounds(balances)
                self.assertLessEqual(lo,score)
                self.assertLessEqual(score,hi)
            budgets = exact.requirements(p)
            for row in budgets:
                self.assertGreaterEqual(exact.bounds(row)[0], p)
            for need,v in exact.points:
                if v >= p:
                    self.assertTrue(any(all(row[k]<=n for k,n in zip(exact.resources,need)) for row in budgets))
            for row in budgets:
                self.assertFalse(any(other != row and all(other[k]<=row[k] for k in row) for other in budgets))

    def test_scalar_and_unreachable(self):
        index = compile_frontier(retro.load_program(ROOT/"examples/release-pipeline.retro"))
        self.assertEqual(index.requirements(0), [{"energy":0}])
        self.assertEqual(index.bounds({"energy":10}), (Fraction(63,64), Fraction(63,64)))
        with self.assertRaises(ValueError):
            index.bounds({})
        with self.assertRaises(ValueError):
            index.requirements(2)
        unreachable = retro.parse("start a\nresource fuel 0 half 1\nhorizon 0\nwant b")
        self.assertEqual(compile_frontier(unreachable).requirements(1), [])

    def test_batch_cli(self):
        cmd = [sys.executable,"-B",str(ROOT/"retro_query.py"),str(ROOT/"station-relay.retro")]
        result = subprocess.run(cmd+["--budget","power=12","coolant=7","--budget","power=20","coolant=8",
                                     "--target","3/4","--target","1"],check=True,capture_output=True)
        doc = json.loads(result.stdout)
        self.assertTrue(doc["exact_frontier"])
        self.assertEqual(len(doc["budgets"]),2)
        self.assertEqual(len(doc["targets"][0]["budgets"]),2)
        for args, code in [(["--budget","power=1"],2),(["--target","1/0"],2),
                           (["--max-states","1","--target","1"],3)]:
            result = subprocess.run(cmd+args,capture_output=True)
            self.assertEqual((result.returncode,result.stdout),(code,b""))
