"""Cross-check compiler transformations against unoptimized planning and history queries."""
from copy import deepcopy
from fractions import Fraction
import math
import random
import unittest

import retro
from retro_query import compile_frontier
from retro_std.optimizer import optimize


def history(model, best):
    details = {}
    answer = retro.solve(model, random.Random(31), best=best, details=details, report_discarded=True)
    return answer, details


class OptimizationEquivalence(unittest.TestCase):
    def assert_equivalent(self, source):
        original = retro.parse(source)
        snapshot = deepcopy(original)
        optimized, _ = optimize(original)
        self.assertEqual(original, snapshot)
        before, after = [], []
        reference = retro.policy(original, engine="point", nodes_out=before)
        result = retro.policy(optimized, engine="shared", nodes_out=after)
        self.assertEqual(result, reference)
        self.assertEqual(after, before)
        self.assertEqual(retro.policy(optimized, engine="shared", first_only=True),
                         (reference[0], before[0].get("action")))
        for best in (True, False):
            self.assertEqual(history(optimized, best), history(original, best))
        if original.pools and retro.monotone_model(original):
            expected = compile_frontier(original)
            actual = compile_frontier(optimized)
            self.assertEqual(actual.resources, expected.resources)
            self.assertEqual(actual.points, expected.points)
            for coords, _ in expected.points:
                for axis, amount in enumerate(coords):
                    if not amount:
                        continue
                    for value in (amount, math.nextafter(amount, 0)):
                        budget = dict(zip(expected.resources, coords))
                        budget[expected.resources[axis]] = value
                        pools = {k: (budget[k], life) for k, (_, life) in original.pools.items()}
                        score = retro.policy(original._replace(pools=pools), engine="point", score_only=True)
                        self.assertEqual(retro.policy(optimized._replace(pools=pools), engine="shared",
                                                      score_only=True), score)
        return optimized, after, result[0]

    def test_shared_values_leave_action_identity_and_observable_balances_intact(self):
        model, nodes, score = self.assert_equivalent("""start entry
horizon 4 exactly
want delivered backup
resource energy 9 half 20
resource scratch 12 half 5
reserve backup energy=1
rule split entry -> left weight 3
risk split 1/3 -> right
rule enter_left left -> a weight 5 scratch=2
rule enter_right right -> b weight 7 scratch=4
rule left_send a -> pending weight 1/3 energy=2
bind left_send primary
rule right_send b -> pending weight 5/4 energy=2
bind right_send secondary
rule check pending -> delivered weight 1 energy=1
risk check 1/5 -> backup
rule impossible entry -> delivered weight 999
window impossible 4 4""")
        self.assertEqual(score, (Fraction(4, 5), Fraction(1, 5)))
        handlers = {r.name: r.handler for group in model.incoming.values() for r in group}
        self.assertEqual([handlers[n["action"]] for n in nodes if n["tick"] == 2],
                         ["primary", "secondary"])
        self.assertEqual(len({n["balances"]["scratch"] for n in nodes if n["tick"] == 3}), 2)

    def test_unused_pool_can_still_block_a_single_branch_by_overflow(self):
        _, _, score = self.assert_equivalent("""start a
horizon 3
want g
resource heat 1e308 half 1000
rule split a -> hot weight 1
risk split 1/2 -> cold
rule heat_up hot -> end weight 1
gain heat_up heat=6e307
rule stay_cool cold -> end weight 1
rule finish end -> g weight 1
gain finish heat=3e307""")
        self.assertEqual(score, (Fraction(1, 2),))

    def test_risk_only_paths_and_non_goal_histories_contribute_mass(self):
        model, _, _ = self.assert_equivalent("""start s
horizon 2
want goal
rule launch s -> lost weight 2
risk launch 1/4 -> fallback
rule recover fallback -> goal weight 4
rule record_loss lost -> dead weight 3
rule late s -> goal weight 1
window late 1 2
rule disconnected orphan -> goal weight 99""")
        answer, details = history(model, True)
        self.assertEqual(answer.path, ("launch[fallback]", "recover"))
        self.assertEqual(details["feasible_mass"], 2)
        self.assertEqual(details["discarded_complete_mass"], Fraction(9, 2))

    def test_random_small_programs(self):
        for seed in range(60):
            rng = random.Random(seed)
            lines = ["start a", f"horizon 3 {rng.choice(['by', 'exactly'])}", "want g b",
                     "resource x 5 half 3", "reserve g x=1", "reserve b x=2"]
            if seed % 2:
                lines.append("resource y 4 half 8")
            for i in range(6):
                src = "a" if i < 2 else rng.choice("abg")
                dst, alt = rng.sample("abg", 2)
                cost = f"x={rng.randrange(3)}"
                if seed % 2:
                    cost += f" y={rng.randrange(3)}"
                lines.extend([f"rule r{i} {src} -> {dst} weight {rng.randint(1,6)}/3 {cost}",
                              f"duration r{i} {rng.randint(1,2)}", f"require r{i} x={rng.randrange(4)}",
                              f"gain r{i} x={rng.randrange(3)}", f"window r{i} {rng.randrange(2)} 2"])
                if rng.choice([True, False]):
                    lines.append(f"risk r{i} {rng.randint(1,4)}/5 -> {alt}")
            with self.subTest(seed=seed):
                self.assert_equivalent("\n".join(lines))

