"""Check disk reuse independently of query order, budgets and solver options."""
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import retro
from retro_query import compile_frontier
from retro_std.cache import write_entry

ROOT = Path(__file__).resolve().parents[1]


class FrontierCache(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)

    def test_cache_reused_across_processes_and_queries(self):
        cmd = [sys.executable, "-B", str(ROOT / "retro_query.py"), str(ROOT / "station-relay.retro")]

        def run(*args):
            return json.loads(subprocess.run(cmd + list(args), capture_output=True, check=True).stdout)

        cold = run("--cache-dir", self.cache, "--target", "3/4")
        self.assertFalse(cold["cache"]["hit"])
        self.assertGreater(cold["cache"]["work_units"], 1)
        query = ["--budget", "power=12", "coolant=7", "--target", "1"]
        hot = run("--cache-dir", self.cache, "--max-states", "1", *query)
        self.assertEqual(hot.pop("cache"), {"hit": True, "work_units": 0})
        self.assertEqual(hot, run(*query))

    def test_scalar_round_trip_at_adjacent_thresholds(self):
        program = retro.parse("""start ready
want delivered
resource energy 0 half 10
horizon 1
rule try ready -> delivered weight 1 energy=5e-324
risk try 1e-5100 -> lost
rule guaranteed ready -> delivered weight 1 energy=3""")
        original = compile_frontier(program, cache_dir=self.cache)
        changed = program._replace(pools={"energy": (8., 10.)})
        limits = retro.Budget(1)
        limits.states = 1
        with patch.object(retro, "primary_frontier", side_effect=AssertionError):
            cached = compile_frontier(changed, cache_dir=self.cache, limits=limits)
        self.assertTrue(cached.cache_hit)
        self.assertEqual(limits.states, 0)
        self.assertEqual(cached.points, original.points)
        self.assertEqual(cached.points[1][1], 1 - Fraction(1, 10**5100))
        previous = Fraction(0)
        for (amount,), p in cached.points:
            self.assertEqual(cached.bounds({"energy": amount}), (p, p))
            self.assertEqual(cached.requirements(p), [{"energy": amount}])
            below = math.nextafter(amount, 0.)
            self.assertEqual(cached.bounds({"energy": below}), (previous, previous))
            previous = p
        limits.deadline = 0
        with self.assertRaises(retro.SearchLimit):
            compile_frontier(program, cache_dir=self.cache, limits=limits)

    def test_exact_and_approximate_caches_are_separate(self):
        for path in ["station-relay.retro", "examples/backup-window.retro"]:
            model = retro.load_program(ROOT / path)
            for epsilon in [0., 0.2, 0.3]:
                with self.subTest(path=path, epsilon=epsilon):
                    plain = compile_frontier(model, epsilon=epsilon)
                    self.assertIsNone(plain.cache_hit)
                    cold = compile_frontier(model, epsilon=epsilon, cache_dir=self.cache)
                    self.assertFalse(cold.cache_hit)
                    with patch.object(retro, "pareto_tables", side_effect=AssertionError), patch.object(
                            retro, "primary_frontier", side_effect=AssertionError):
                        cached = compile_frontier(model, epsilon=epsilon, cache_dir=self.cache)
                    self.assertTrue(cached.cache_hit)
                    self.assertEqual(cached.projections, plain.projections)
                    self.assertEqual(cached.points, plain.points)
                    for coords, p in plain.points:
                        balances = dict(zip(plain.resources, coords))
                        self.assertEqual(cached.bounds(balances), plain.bounds(balances))
                        self.assertEqual(cached.requirements(p), plain.requirements(p))

    def test_invalidation_and_incomplete_search(self):
        model = retro.load_program(ROOT / "station-relay.retro")
        with self.assertRaises(retro.SearchLimit):
            compile_frontier(model, cache_dir=self.cache, limits=retro.Budget(1))
        self.assertFalse(list(self.cache.rglob("*.json")))
        self.assertFalse(compile_frontier(model, cache_dir=self.cache).cache_hit)
        reordered = model._replace(pools=dict(reversed(list(model.pools.items()))))
        for changed in [reordered, model._replace(horizon=4), model._replace(by=not model.by),
                        model._replace(pools=dict(model.pools, power=(12., 132.)))]:
            self.assertFalse(compile_frontier(changed, cache_dir=self.cache).cache_hit)
        model.incoming["archive"][-1].risk = (Fraction(1, 3), "packet")
        self.assertFalse(compile_frontier(model, cache_dir=self.cache).cache_hit)
        with patch.object(retro, "__version__", "changed"):
            self.assertFalse(compile_frontier(model, cache_dir=self.cache).cache_hit)

    def test_corrupt_and_malformed_entries_are_rebuilt(self):
        model = retro.load_program(ROOT / "retry.retro")
        expected = compile_frontier(model, cache_dir=self.cache)
        path, = (self.cache / "frontier").glob("*.json")
        path.write_bytes(b"{")
        self.assertFalse(compile_frontier(model, cache_dir=self.cache).cache_hit)
        payload = json.loads(path.read_bytes())["payload"]
        first, second = payload["points"][:2]
        for updates in [{"resources": ["x"]}, {"points": []}, {"points": [second]},
                        {"points": [first, first]}, {"points": [first, ["inf", "1"]]},
                        {"points": [first, [second[0], "2"]]}, {"projections": [[]]}]:
            with self.subTest(updates=updates):
                write_entry(self.cache, "frontier", path.stem, {**payload, **updates})
                rebuilt = compile_frontier(model, cache_dir=self.cache)
                self.assertFalse(rebuilt.cache_hit)
                self.assertEqual(rebuilt.points, expected.points)
                self.assertTrue(compile_frontier(model, cache_dir=self.cache).cache_hit)
