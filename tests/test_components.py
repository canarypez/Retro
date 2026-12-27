import math
from fractions import Fraction
from pathlib import Path
import unittest

import retro
from retro_query import compile_frontier

ROOT = Path(__file__).resolve().parents[1]
HEADER = "start ready\nwant protected\nhorizon 6 by\nresource energy 6 half 100\n"
DOUBLE = """rule write1 ready -> w1 weight 1 energy=2
rule check1 w1 -> local_ok weight 1 energy=1
risk check1 1/4 -> failed
rule write2 local_ok -> w2 weight 1 energy=2
rule check2 w2 -> protected weight 1 energy=1
risk check2 1/4 -> recover
rule slower recover -> w3 weight 1 energy=1
rule check3 w3 -> protected weight 1 energy=1
risk check3 1/2 -> failed"""
SINGLE = """rule write1 ready -> w1 weight 1 energy=2
rule check1 w1 -> protected weight 1 energy=1
risk check1 1/4 -> retry
rule write2 retry -> w2 weight 1 energy=2
rule check2 w2 -> protected weight 1 energy=1
risk check2 1/4 -> failed"""


def enumerate_backup(double, ticks, initial):
    # Walk every verification outcome. Both examples have one action per live state.
    def attempt(time, balance, stage):
        cost = 1 if double and stage == 2 else 2
        if time < 2 or balance < cost:
            return 0
        after_write = (balance-cost) * (0.5**0.01)
        if after_write < 1:
            return 0
        remaining = (after_write-1) * (0.5**0.01)
        next_stage = lambda: attempt(time-2, remaining, stage+1)
        if double and stage == 0:
            return Fraction(3,4)*next_stage()
        if stage == (1 if double else 0):
            return Fraction(3,4) + Fraction(1,4)*next_stage()
        return Fraction(1,2) if double else Fraction(3,4)
    return attempt(ticks, initial, 0)


class Components(unittest.TestCase):
    def test_exhaustive_composition(self):
        for double, filename, body in [(True,"double-archive",DOUBLE),(False,"single-backup",SINGLE)]:
            component = retro.load_program(ROOT/"examples"/(filename+".retro"))
            for horizon in range(7):
                model = component._replace(horizon=horizon)
                manual = retro.parse(HEADER+body)._replace(horizon=horizon)
                index = compile_frontier(model)
                self.assertEqual(index.points, compile_frontier(manual).points)
                balances = {float(x) for x in range(12)}
                for (x,), _ in index.points:
                    balances.update((x, math.nextafter(x,0)))
                for x in balances:
                    self.assertEqual(index.bounds({"energy":x})[0], enumerate_backup(double,horizon,x))

    def test_entry_and_exit_contracts(self):
        src = """component probe pool floor
requires %pool=6
ensures success %pool=%floor
ensures failure %pool=4
rule test entry -> success weight 1 %pool=1
duration test 2
risk test 1/4 -> failure
end
start s
want g f
resource e 0 half 2
horizon 2
use a probe s g f e 3"""
        model = retro.parse(src)
        rule = model.incoming["g"][0]
        threshold = rule.guards["e"]
        self.assertIsNone(retro.advance(rule, {"e":math.nextafter(threshold,0)}, model.pools))
        self.assertGreaterEqual(retro.advance(rule, {"e":threshold}, model.pools)["e"],4)
        self.assertEqual(retro.parse(src.replace("e 3","e 12")).incoming["g"][0].guards["e"],
                         retro.minimum_entry(rule,"e",2,12))
        self.assertEqual(retro.parse(src.replace("=6","=60")).incoming["g"][0].guards["e"],60)

    def test_invalid_wiring(self):
        base = HEADER+"component c\nrule go entry -> success weight 1\nend\n"
        for change, message in [
            (base+"use a c ready protected protected","distinct ports"),
            (base+"use a c ready protected failed 3","arguments"),
            (base+"use a c ready protected failed\nuse a c ready protected failed","duplicate instance"),
            (base.replace("rule go entry -> success weight 1","use x c entry success failure")+
             "use a c ready protected failed","recursive component"),
            (base.replace("weight 1","weight %missing")+"use a c ready protected failed","unknown component parameter")]:
            with self.assertRaisesRegex(ValueError,message):
                retro.parse(change)

