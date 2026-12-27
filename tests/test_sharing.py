"""Verify score equivalence independently of concrete action identity."""
from collections import defaultdict
from fractions import Fraction
import random
import unittest

import retro
from retro_std.sharing import analyze, live_pools


class SharingTests(unittest.TestCase):
    def test_cyclic_equivalence_preserves_goals_and_start(self):
        model = retro.parse("""start z
horizon 5 by
want delivered deferred
rule send z -> delivered weight 1
risk send 1/4 -> z
bind send send_primary
rule other a -> delivered weight 9
risk other 1/4 -> a
bind other send_alternate
rule different b -> deferred weight 1
risk different 1/4 -> b""")
        reps, live = analyze(model)
        self.assertEqual(reps["a"], "z")
        self.assertEqual(reps["z"], "z")
        self.assertNotEqual(reps["z"], reps["b"])
        self.assertNotEqual(reps["delivered"], reps["deferred"])
        self.assertEqual(set(live), set(reps))

    def test_transition_properties_and_paired_exits(self):
        source = """start a
horizon 4
want g h i j
resource p 3 half 3
rule x a -> g weight 1 p=1
risk x 1/4 -> i
rule y b -> g weight 1 p=1
risk y 1/4 -> i"""
        for variant in [source.replace("y 1/4", "y 1/3"), source.replace("y 1/4 -> i", "y 1/4 -> j"),
                        source.replace("y b -> g weight 1 p=1","y b -> g weight 1 p=2"),
                        source+"\nduration y 2", source+"\nrequire y p=2",
                        source+"\ngain y p=2", source+"\nwindow y 1 2"]:
            with self.subTest(model=variant):
                reps, _ = analyze(retro.parse(variant))
                self.assertNotEqual(reps["a"], reps["b"])

        # Both sources have the same sets of success and failure targets, but
        # their pairings differ and so do their best secondary scores.
        crossed = source.replace("y 1/4 -> i", "y 1/4 -> j") + """
rule a2 a -> h weight 1 p=1
risk a2 1/4 -> j
rule b2 b -> h weight 1 p=1
risk b2 1/4 -> i"""
        reps, _ = analyze(retro.parse(crossed.replace("horizon 4","horizon 4 by")))
        self.assertNotEqual(reps["a"], reps["b"])

    def test_resources_propagate_around_cycles_and_both_exits(self):
        model = retro.parse("""start a
horizon 4 by
want g h
resource p 3 half 3
resource q 2 half 3
resource r 8 half 5
resource extra 0 half 3
reserve h r=1
rule begin a -> b weight 1 p=2
gain begin extra=10
rule next b -> g weight 1
risk next 1/4 -> c
rule repeat c -> a weight 1
require repeat q=1
rule finish c -> h weight 1""")
        _, live = analyze(model)
        for state in "abc":
            self.assertEqual(live[state], frozenset("pqr"))
        self.assertEqual(live["h"], frozenset("r"))
        self.assertEqual(live["g"], frozenset())
        actions = defaultdict(list)
        for group in model.incoming.values():
            for rule in group:
                actions[rule.source].append(rule)
        self.assertEqual(live_pools(model, actions, primary_only=True)["a"], frozenset("pq"))

    def test_overflow_retains_even_unread_resources(self):
        model = retro.parse("""start a
horizon 1 by
want b
resource p 5 half 1e20
resource q 9 half 7
rule finish a -> b weight 1
gain finish p=1e308""")
        self.assertFalse(retro.monotone_model(model))
        _, live = analyze(model)
        self.assertEqual(live["a"], frozenset("pq"))

    def test_random_duplicated_graphs_match_forward_enumeration(self):
        for seed in range(25):
            rng = random.Random(seed)
            src = ["start a", "want g h", "resource p 3 half 5", "resource q 4 half 8",
                   "reserve h q=1", "horizon 3 " + rng.choice(["by","exactly"])]
            for i, state in enumerate("aabbcc"):
                main, alt = rng.sample("abcgh", 2)
                pool = rng.choice("pq")
                cost = rng.randrange(3)
                risk = rng.choice(["1/2", "1/3"])
                for suffix in ["", "2"]:
                    def target(s):
                        return s + suffix if s in "abc" else s
                    src += [f"rule r{i}_{suffix} {target(state)} -> {target(main)} weight 1 {pool}={cost}",
                            f"risk r{i}_{suffix} {risk} -> {target(alt)}"]
            model = retro.parse("\n".join(src))
            reps, live = analyze(model)
            for state in "abc":
                self.assertEqual(reps[state], reps[state+"2"])

            def score(state, tick, balances):
                stop = model.by or tick == model.horizon
                best = (int(stop and state == "g"), int(stop and state == "h" and balances["q"] >= 1))
                if tick == model.horizon:
                    return best
                for group in model.incoming.values():
                    for rule in group:
                        if rule.source != state:
                            continue
                        after = retro.advance(rule, balances, model.pools)
                        if after is None:
                            continue
                        p, alt = rule.risk
                        good = score(rule.target, tick+1, after)
                        bad = score(alt, tick+1, after)
                        best = max(best, tuple((1-p)*u+p*v for u,v in zip(good,bad)))
                return best

            for state, canonical in reps.items():
                balance = {"p": 3, "q": 4}
                projected = {key: v if key in live[state] else 0 for key,v in balance.items()}
                self.assertEqual(score(state, 0, balance), score(canonical, 0, projected))

    def test_long_chain_splits_without_recursion(self):
        edges = {f"s{i+1}": [retro.Rule(f"r{i}", f"s{i}", f"s{i+1}", Fraction(1), {})]
                 for i in range(2000)}
        reps, _ = analyze(retro.Program({}, edges, "s0", ["s2000"], 1000, {}))
        self.assertEqual(len(set(reps.values())), 2001)
