import math
import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import retro


class RetroTests(unittest.TestCase):
    def test_forward_oracle(self):
        # Enumerate forward without calling the engine's transition helpers.
        for seed in range(400):
            rng = random.Random(seed)
            horizon = rng.randrange(5)
            initial = rng.randrange(2, 12)
            source = [f"horizon {horizon}", "start a", "want a b", "reserve a p=1",
                      f"resource p {initial} half 2"]
            actions = []
            for i in range(6):
                src, dst = rng.choices("ab", k=2)
                cost, gain, guard = (rng.randrange(3) for _ in range(3))
                ticks = rng.randint(1, 2)
                first = rng.randrange(2)
                actions.append((src, dst, cost, gain, guard, ticks, first))
                source.extend([f"rule r{i} {src} -> {dst} weight 1 p={cost}",
                               f"gain r{i} p={gain}", f"require r{i} p={guard}",
                               f"duration r{i} {ticks}", f"window r{i} {first} 4"])
            rng.shuffle(source)
            program = retro.parse("\n".join(source))
            paths = {"a": {}, "b": {}}

            def forward(state, tick, p, path):
                if tick == horizon and (state != "a" or p >= 1):
                    paths[state][path] = p
                for i, (src, dst, cost, gain, guard, ticks, first) in enumerate(actions):
                    if state == src and first <= tick and tick + ticks <= horizon and p >= max(cost, guard):
                        balance = p - cost
                        for _ in range(ticks):
                            balance *= 2**(-1/2)
                        forward(dst, tick + ticks, balance+gain, path+(f"r{i}",))

            forward("a", 0, initial, ())
            expected = next((g for g in paths if paths[g]), None)
            result = retro.solve(program, rng)
            with self.subTest(seed=seed):
                if expected is None:
                    self.assertIsNone(result)
                else:
                    goal, _, count, path, budget = result
                    self.assertEqual((goal, count, budget["p"]), (expected, len(paths[expected]), paths[expected][path]))
                self.assertEqual(retro.policy(program, score_only=True),
                                     tuple(int(g == expected) for g in paths))

    def test_overflow_is_local(self):
        p = retro.parse("start s\nhorizon 1\nresource p 1e308 half 1e308\nwant g\n"
                        "rule x s -> g weight 1\ngain x p=1e308\nrule ok s -> g weight 1")
        self.assertEqual(retro.solve(p, random.Random(1))[3], ("ok",))
        self.assertEqual(retro.policy(p, score_only=True), (1,))

    def test_limits_wait_and_diagnostics(self):
        p = retro.parse("window go 1 1\nwait pause s\nrule go s -> g weight 1\nstart s\nhorizon 2\nwant g")
        self.assertEqual(retro.solve(p, random.Random(0))[3], ("pause", "go"))
        with self.assertRaises(retro.SearchLimit):
            retro.policy(p, limits=retro.Budget(1, 10))
        for fragment, message in [("ruel x", "did you mean 'rule'"), ("horizon 1001", "0..1000"),
                                  ("rule x a -> a weight 1\nrule x b -> a weight 1", "first declared at <string>:1")]:
            with self.assertRaisesRegex(ValueError, message):
                retro.parse(fragment)

    def test_risk_and_repairs(self):
        p = retro.parse("start a\nhorizon 1\nwant g\nrule gamble a -> miss weight 9\n"
                        "risk gamble 1/3 -> g\nrule sure a -> g weight 1")
        samples = [retro.solve(p, random.Random(i)) for i in range(600)]
        self.assertTrue(all(item[2] == 2 for item in samples))
        hits = sum(item[3] == ("gamble[g]",) for item in samples)
        self.assertTrue(403 < hits < 497)
        self.assertEqual(retro.policy(p, score_only=True), (1,))
        p = retro.parse((ROOT / "beacon.retro").read_text())
        setting = next(s for s in retro.explain_failure(p, "broadcast") if "set charge=" in s)
        threshold = float(setting.split("=")[1].split()[0])
        for amount, expected in [(threshold, "broadcast"), (math.nextafter(threshold, 0), "ping")]:
            p[0]["charge"] = amount, p[0]["charge"][1]
            self.assertEqual(retro.solve(p, random.Random(7))[0], expected)
        station = retro.load_program(ROOT / "station-relay.retro")
        self.assertEqual(retro.size_resource(station, "power", Fraction(39, 50), 30), 6)
