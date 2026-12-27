from fractions import Fraction
from pathlib import Path
import random
import unittest

import retro
from retro_scale import Planner


class IncrementalPlanning(unittest.TestCase):
    def test_random_against_exhaustive_histories(self):
        for seed in range(80):
            rng = random.Random(seed)
            lines = ["start s", "want g s", f"horizon 4 {rng.choice(['by','exactly'])}",
                     "resource x 5 half 8", "resource y 3 half 6", "reserve g y=1"]
            for i in range(5):
                src, dst = rng.choices(["s","g"], k=2)
                alt = "s" if dst == "g" else "g"
                lines.extend([f"rule a{i} {src} -> {dst} weight 1 x={rng.randrange(3)}",
                              f"gain a{i} y={rng.randrange(2)}",f"require a{i} y={rng.randrange(3)}",
                              f"risk a{i} 1/3 -> {alt}", f"duration a{i} {rng.randint(1,2)}",
                              f"window a{i} {rng.randrange(2)} 3"])
            model = retro.parse("\n".join(lines))

            def exhaustive(state, tick, budget):
                best = int(state == "g" and (model.by or tick == 4) and budget["y"] >= 1)
                for group in model.incoming.values():
                    for r in group:
                        if r.source != state or not r.available(tick,4):
                            continue
                        after = retro.advance(r,budget,model.pools)
                        if after is not None:
                            p,alt = r.risk
                            end = tick + r.ticks
                            best = max(best,(1-p)*exhaustive(r.target,end,after)
                                       + p*exhaustive(alt,end,after))
                return best

            exact = exhaustive("s",0,{"x":5,"y":3})
            solver = Planner(model)
            low,high = 0,1
            for steps in (0,1,2,3,10,1000):
                a,b = solver.refine(steps)
                self.assertTrue(low <= a <= exact <= b <= high,seed)
                low,high = a,b
            self.assertEqual((low,high),(exact,exact))

    def test_dead_resource_at_component_exit(self):
        model = retro.parse("""component choice
rule a entry -> success weight 1 x=1
rule b entry -> success weight 1 x=2
end
start s
horizon 2
resource x 4 half 100
want g
use c choice s next failed
rule finish next -> g weight 1
risk finish 1/4 -> failed""")
        shared, full = Planner(model),Planner(model,share=False)
        self.assertEqual(shared.refine(10),full.refine(10))
        self.assertLess(shared.expanded,full.expanded)
        self.assertEqual(shared.refine(1),(Fraction(3,4),)*2)

    def test_gap_and_resume(self):
        model = retro.load_program(Path(__file__).resolve().parents[1]/"station-relay.retro")
        solver = Planner(model)
        self.assertEqual(solver.refine(100,gap=1),(0,1))
        lo,hi = solver.refine(100,gap="1/20")
        self.assertLessEqual(hi-lo,Fraction(1,20))
        self.assertEqual(solver.refine(100),(Fraction(18,25),)*2)
        completed = solver.expanded
        solver.refine(100)
        self.assertEqual(solver.expanded,completed)
