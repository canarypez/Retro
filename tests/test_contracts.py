import json
import math
import random
import unittest
from fractions import Fraction
from pathlib import Path
import retro
import dispatch_core

ROOT = Path(__file__).resolve().parents[1]

class Contracts(unittest.TestCase):
    def golden(self, name, **values):
        expected = json.loads((ROOT/"tests"/"golden"/(name+".json")).read_text())
        self.assertEqual(dict(semantics=retro.SEMANTICS, **values), expected)

    def test_goldens(self):
        load = lambda filename: retro.load_program(ROOT/filename)
        beacon = load("beacon.retro")
        sample = retro.solve(beacon,random.Random(7))
        threshold = next(s for s in retro.explain_failure(beacon,"broadcast") if "set charge=" in s)
        self.golden("beacon",balance=sample.balances["charge"],minimum=float(threshold.split("=")[1].split()[0]))
        for name,file in [("archive","examples/archive-transfer.retro"),("frontier","retry.retro")]:
            curve,_ = retro.primary_frontier(load(file),retro.Budget())
            self.golden(name,levels=[a for a,p in curve],probabilities=[str(p) for a,p in curve])
        self.golden("taskqueue",probability=str(retro.policy(load("examples/task-queue.retro"),score_only=True)[0]))
        plan = dispatch_core.calculate(dispatch_core.DEFAULT)
        self.golden("dispatch",extra=plan.extra,comparison=[[str(v) for v in row] for row in plan.comparison])

    def test_two_pool_crosscheck(self):
        for seed in range(100):
            rng = random.Random(seed)
            src = ["start a","resource x 1 half 5","resource y 1 half 3","want b a",
                   "reserve b x=1 y=2",f"horizon 4 {rng.choice(['by','exactly'])}"]
            for i in range(5):
                a,b = rng.choices("ab",k=2)
                src += [f"rule r{i} {a} -> {b} weight 1 x={rng.randrange(3)} y={rng.randrange(3)}",
                        f"duration r{i} {rng.randint(1,2)}",f"gain r{i} y={rng.randrange(3)}",
                        f"window r{i} {rng.randrange(2)} 4",f"risk r{i} 1/4 -> {'b' if b=='a' else 'a'}"]
            model = retro.parse("\n".join(src))
            points = retro.pareto_tables(model,retro.Budget())[0,"a"]
            for a,b,_ in points:
                for x,y in [(a,b),(max(0,math.nextafter(a,-math.inf)),b),(a,max(0,math.nextafter(b,-math.inf))),(a+2,b+3)]:
                    model.pools.update(x=(x,5),y=(y,3))
                    expected = max(v for px,py,v in points if px<=x and py<=y)
                    self.assertEqual(retro.policy(model,score_only=True,engine="point"),expected)

    def test_long_policy(self):
        model=retro.parse("start a\nhorizon 300 by\nresource x 8 half 500\nresource y 9 half 500\n"
                          "want b\nwait hold a\nrule go a -> b weight 1 x=1 y=2\nwindow go 299 299")
        nodes=[]
        self.assertEqual(retro.policy(model,nodes_out=nodes)[0],(1,))
        self.assertEqual(nodes[-1]["tick"],300)
