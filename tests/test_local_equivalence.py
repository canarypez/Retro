"""Compare repeated, absolute-time decisions with fresh point-policy searches."""
from dataclasses import replace
from fractions import Fraction
import math
import random
import unittest

import retro
from retro_std.local import LocalPlanner
from retro_std.optimizer import optimize


def fresh_decision(model, state, tick, balances):
    """Restart the original model with its windows relative to the observation."""
    incoming = {
        dst: [replace(r, window=(r.window[0] - tick, r.window[1] - tick)) for r in group]
        for dst, group in model.incoming.items()
    }
    pools = {k: (balances[k], life) for k, (_, life) in model.pools.items()}
    remaining = model._replace(start=state, horizon=model.horizon - tick,
                               incoming=incoming, pools=pools)
    return retro.policy(remaining, engine="point", first_only=True)


class LocalEquivalence(unittest.TestCase):
    def test_equivalent_branches_keep_their_own_actions(self):
        source = retro.parse("""start root
horizon 2 by
want g b
rule route root -> east weight 1
risk route 1/3 -> west
rule z east -> g weight 1
risk z 1/4 -> b
rule a east -> g weight 2
risk a 1/4 -> b
rule y west -> g weight 3
risk y 1/4 -> b
rule c west -> g weight 1
risk c 1/4 -> b
rule again g -> g weight 1""")
        score = (Fraction(3, 4), Fraction(1, 4))
        for model in (source, optimize(source)[0]):
            planner = LocalPlanner(model)
            self.assertEqual(planner.decide("root", 0, {}), (score, "route"))
            for region, name in [("west", "c"), ("east", "a"), ("west", "c")]:
                self.assertEqual(planner.decide(region, 1, {}), (score, name))
            self.assertEqual(planner.decide("g", 2, {}), ((1, 0), None))

    def test_reserve_boundary_and_absolute_window(self):
        source = retro.parse("""start s
horizon 3 by
want g b
resource energy 8 half 1
resource credit 8 half 1
reserve g energy=1
reserve b credit=1
wait stay s
rule publish s -> g weight 1
window publish 1 1
rule preview s -> b weight 1
window preview 1 2
rule again g -> g weight 1""")
        for model in (source, optimize(source)[0]):
            planner = LocalPlanner(model)
            # A single observation dict may change between requests.
            observed = {"credit": 2., "energy": 2.}
            self.assertEqual(planner.decide("s", 1, observed), ((1, 0), "publish"))
            observed["energy"] = math.nextafter(2., 0.)
            self.assertEqual(planner.decide("s", 1, observed), ((0, 1), "preview"))
            observed["energy"] = 2.
            self.assertEqual(planner.decide("s", 2, observed), ((0, 1), "preview"))
            self.assertEqual(planner.decide("s", 1, observed), ((1, 0), "publish"))
            self.assertEqual(planner.decide("g", 2, observed), ((1, 0), None))
            observed["credit"] = 0.
            self.assertEqual(planner.decide("s", 2, observed), ((0, 0), "preview"))

    def test_gain_overflow_changes_the_best_action(self):
        source = retro.parse("""start s
horizon 1
want g b
resource load 0 half 1000
rule publish s -> g weight 1
gain publish load=1e308
rule preview s -> b weight 1""")
        for model in (source, optimize(source)[0]):
            planner = LocalPlanner(model)
            for amount, expected in [(0., ((1, 0), "publish")), (1e308, ((0, 1), "preview")),
                                     (0., ((1, 0), "publish"))]:
                self.assertEqual(planner.decide("s", 0, {"load": amount}), expected)

    def test_random_observations_on_reachable_snapshots(self):
        for seed in range(40):
            rng = random.Random(seed)
            rows = ["start s", "want g b", f"horizon 4 {rng.choice(['by', 'exactly'])}",
                    "rule route s -> a weight 1", "risk route 1/3 -> b"]
            keys = [f"p{i}" for i in range(seed % 5)]
            rows.extend(f"resource {k} 6 half {rng.randint(2, 7)}" for k in keys)
            if keys:
                rows.extend([f"reserve g {keys[0]}=1", f"reserve b {keys[-1]}=1"])
            for i, src in enumerate("aabbgg"):
                dst, alternate = rng.sample("abg", 2)
                cost = f" {rng.choice(keys)}={rng.randrange(3)}" if keys else ""
                rows.extend([f"rule r{i} {src} -> {dst} weight 1{cost}",
                             f"window r{i} {rng.randrange(3)} {rng.randint(2, 3)}",
                             f"duration r{i} {rng.randint(1, 2)}"])
                if rng.randrange(2):
                    rows.append(f"risk r{i} {rng.randint(1, 4)}/5 -> {alternate}")
                if keys:
                    rows.extend([f"require r{i} {rng.choice(keys)}={rng.randrange(4)}",
                                 f"gain r{i} {rng.choice(keys)}={rng.randrange(3)}"])
            source = retro.parse("\n".join(rows))
            nodes = []
            retro.policy(source, engine="point", nodes_out=nodes)
            planners = [LocalPlanner(source), LocalPlanner(optimize(source)[0])]
            for node in nodes:
                state, tick = node["state"], node["tick"]
                measured = {k: float(rng.randrange(6)) for k in reversed(keys)}
                for budget in [node["balances"], measured, node["balances"]]:
                    expected = fresh_decision(source, state, tick, budget)
                    for optimized, planner in enumerate(planners):
                        with self.subTest(seed=seed, state=state, tick=tick, budget=budget,
                                          optimized=bool(optimized)):
                            self.assertEqual(planner.decide(state, tick, budget), expected)
