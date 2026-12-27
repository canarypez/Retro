import json
import math
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import retro


def model(horizon, routes):
    lines = ["start s", "want g", f"horizon {horizon} by",
             "resource p 40 half 10000", "resource q 40 half 10000"]
    for i, (p, q, risk) in enumerate(routes):
        lines.extend([f"rule r{i} s -> g weight 1 p={p} q={q}", f"risk r{i} {risk} -> s"])
    return retro.parse("\n".join(lines))


class ParetoTests(unittest.TestCase):
    def test_golden_and_boundaries(self):
        program = model(2, [(3, 7, "1/2")])
        points = retro.pareto_tables(program, retro.Budget())[0, "s"]
        data = dict(semantics=retro.SEMANTICS, points=[[x, y, str(p)] for x, y, (p,) in points])
        fixture = Path(__file__).parent / "golden" / "two_pool.json"
        self.assertEqual(data, json.loads(fixture.read_text()))
        for x, y, (p,) in points[1:]:
            for a,b in [(x,y), (math.nextafter(x,0),y), (x,math.nextafter(y,0))]:
                program.pools.update(p=(a,10000), q=(b,10000))
                actual = retro.policy(program, engine="point", score_only=True)[0]
                self.assertEqual(actual >= p, (a,b) == (x,y))

    def test_solver_and_display_guarantees(self):
        program = model(4, [(1,9,"1/2"), (9,1,"1/3"), (5,5,"1/4")])
        exact = retro.pareto_tables(program, retro.Budget())[0,"s"]
        eps = Fraction(1,10)
        for relative in (None, 0.01):
            args = SimpleNamespace(epsilon=eps, pareto_epsilon=relative)
            _, doc, _ = retro.run_frontier(program, args, retro.Budget())
            if relative:
                self.assertGreater(doc["pruned_points"], 0)
            rows = doc["breakpoints"]
            self.assertLess(len(rows), doc["root_points"])
            raw = retro.pareto_tables(program, retro.Budget(), epsilon=relative or 0.)[0,"s"]
            xs = {a for a,b,v in exact + raw}
            ys = {b for a,b,v in exact + raw}
            for x in xs:
                for y in ys:
                    def at(points):
                        return max(v[0] for a,b,v in points if a<=x and b<=y)
                    available = [row for row in rows if row["minimum_initial"]["p"]<=x
                                 and row["minimum_initial"]["q"]<=y]
                    lower = max(Fraction(row["probability"]) for row in available)
                    upper = max(Fraction(row["upper"]) for row in available)
                    self.assertLessEqual(lower, at(raw))
                    self.assertLessEqual(at(raw), at(exact))
                    self.assertLessEqual(at(raw), upper)
                    self.assertLessEqual(upper-lower, eps)
