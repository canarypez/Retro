import math
import random
import unittest
from bisect import bisect_right
from fractions import Fraction
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import retro


class FrontierTests(unittest.TestCase):
    def test_split_actions_preserve_bits(self):
        rng = random.Random(19)
        for _ in range(20000):
            initial, cost, gain = rng.uniform(20, 900), rng.random()*15, rng.random()*20
            ticks, life = rng.randint(2, 10), rng.uniform(1, 60)
            step = retro.decay_step(life)
            batch = retro.balance_after(initial, cost, step, gain, ticks)
            split = retro.balance_after(initial, cost, step, 0)
            for _ in range(ticks-2):
                split = retro.balance_after(split, 0, step, 0)
            self.assertEqual(batch.hex(), retro.balance_after(split, 0, step, gain).hex())

    def test_breakpoints_against_independent_point_solver(self):
        for seed in range(70):
            rng = random.Random(seed)
            source = [f"horizon 4 {rng.choice(['exactly','by'])}", "resource p 0 half 3",
                      "start a", "want b a", "reserve b p=1"]
            for i in range(5):
                src, dst = rng.choices("ab", k=2)
                source.extend([f"rule r{i} {src} -> {dst} weight 1 p={rng.randrange(4)}",
                               f"gain r{i} p={rng.randrange(3)}", f"duration r{i} {rng.randint(1,2)}",
                               f"risk r{i} 1/4 -> {'b' if dst == 'a' else 'a'}"])
            model = retro.parse("\n".join(source))
            curve, _ = retro.primary_frontier(model, retro.Budget())
            for level, _ in curve:
                for x in {level, max(0, math.nextafter(level, -math.inf)), math.nextafter(level, math.inf)}:
                    want = curve[bisect_right(curve, x, key=lambda pair: pair[0])-1][1]
                    model.pools["p"] = x, 3
                    self.assertEqual(retro.policy(model, engine="point", score_only=True)[0], want)

    def test_by_counts_stopping_once(self):
        model = retro.parse("start s\nhorizon 3 by\nwant g\nrule go s -> g weight 1/3\nwait stay g")
        details = {}
        result = retro.solve(model, None, best=True, details=details, report_discarded=True)
        self.assertEqual(result.count, 3)
        self.assertEqual(details["feasible_mass"], 1)
        self.assertEqual(details["discarded_complete_mass"], 0)
        nodes = []
        retro.policy(model, nodes_out=nodes)
        self.assertEqual((nodes[-1]["status"], nodes[-1]["tick"]), ("accepted", 1))

    def test_real_case_and_long_horizon(self):
        model = retro.load_program(ROOT/"examples"/"archive-transfer.retro")
        self.assertEqual(retro.size_resource(model, "cold", Fraction(49,50), 10), 1)
        curve, _ = retro.primary_frontier(model, retro.Budget())
        self.assertEqual([p for _,p in curve], [0,Fraction(3,4),Fraction(19,20),Fraction(79,80)])
        long = retro.parse("start s\nhorizon 1000\nwant g\nresource r 1 half 1000\n"
                           "wait stay s\nrule finish s -> g weight 1\nwindow finish 999 999")
        nodes = []
        self.assertEqual(retro.policy(long, nodes_out=nodes)[0], (1,))
        self.assertEqual(nodes[-1]["tick"], 1000)
