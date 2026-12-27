import math
import random
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import retro
from retro_query import compile_frontier


class ThreePools(unittest.TestCase):
    def test_exact_and_relaxed_at_boundaries(self):
        for seed in range(16):
            rng = random.Random(seed)
            lines = ["start a", "want g a", "horizon 3 " + rng.choice(["by", "exactly"]),
                     "reserve g z=1", "resource x 0 half 9", "resource y 0 half 6", "resource z 0 half 5"]
            for i in range(3):
                costs = " ".join(f"{k}={rng.randrange(4)}" for k in "xyz")
                lines += [f"rule r{i} a -> g weight 1 {costs}", f"risk r{i} {i+1}/5 -> a",
                          f"gain r{i} y={rng.randrange(3)}", f"duration r{i} {rng.randint(1,2)}"]
            program = retro.parse("\n".join(lines))
            exact = compile_frontier(program)
            approx = compile_frontier(program, epsilon=0.3)
            for coords, p in exact.points:
                for axis in [None,0,1,2]:
                    budget = dict(zip("xyz", coords))
                    if axis is not None:
                        k = "xyz"[axis]
                        budget[k] = math.nextafter(budget[k], 0)
                    model = program._replace(pools={k:(v,program.pools[k][1]) for k,v in budget.items()})
                    reference = retro.policy(model, engine="point", score_only=True)[0]
                    self.assertEqual(exact.bounds(budget), (reference,reference))
                    lo, hi = approx.bounds(budget)
                    self.assertLessEqual(lo, reference)
                    self.assertLessEqual(reference, hi)
                eligible = [c for c,v in exact.points if v >= p]
                minimal = [c for c in eligible if not any(d != c and all(a<=b for a,b in zip(d,c))
                                                           for d in eligible)]
                self.assertEqual(exact.requirements(p), [dict(zip("xyz",c)) for c in minimal])

    def test_policy_and_display(self):
        path = Path(__file__).resolve().parents[1]/"examples"/"backup-window.retro"
        program = retro.load_program(path)
        long = program._replace(horizon=11)
        self.assertEqual(retro.policy(long,score_only=True),retro.policy(long,score_only=True,engine="point"))
        _, doc, _ = retro.run_frontier(program, SimpleNamespace(epsilon=Fraction(1,10)),retro.Budget())
        self.assertEqual(len(doc["resources"]),3)
        index = compile_frontier(program)
        for c,p in index.points:
            rows = [row for row in doc["breakpoints"] if all(row["minimum_initial"][k]<=v
                    for k,v in zip(index.resources,c))]
            lo = max(Fraction(r["probability"]) for r in rows)
            hi = max(Fraction(r["upper"]) for r in rows)
            self.assertTrue(lo <= p <= hi and hi-lo <= Fraction(1,10))
