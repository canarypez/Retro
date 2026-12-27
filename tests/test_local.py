"""Regression tests for persistent decisions, local edits and deep policies."""
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

import retro
import retro_runtime
from retro_std import ir
from retro_std.local import LocalPlanner
from retro_std.optimizer import optimize

ROOT = Path(__file__).resolve().parents[1]


class LocalPlanning(unittest.TestCase):
    def test_long_sparse_model_and_degraded_observation(self):
        program = retro.load_program(ROOT / "examples/edge-sync.retro")
        nodes = []
        scores, _ = retro.policy(program, nodes_out=nodes)
        self.assertEqual(scores, (Fraction(17, 20), Fraction(3, 20)))
        self.assertEqual(max(n["tick"] for n in nodes), 1000)
        planner = LocalPlanner(program)
        self.assertEqual(planner.decide("waiting", 0, nodes[0]["balances"]), (scores, "sleep"))
        west = next(n for n in nodes if n["state"] == "west")
        before = planner.stats["evaluations"]
        self.assertEqual(planner.decide("west", 998, west["balances"])[1], "full_west")
        self.assertEqual(planner.stats["evaluations"], before)
        changed = dict(west["balances"], power=2.)
        self.assertEqual(planner.decide("west", 998, changed), ((0, 1), "compact_west"))
        self.assertEqual(planner.stats["evaluations"] - before, 1)

    def test_thousand_ticks_no_pool_and_timeout(self):
        model = retro.parse("start a\nhorizon 1000\nwant g b\nwait stay a\n"
                            "window stay 0 998\nrule last a -> g weight 1\n"
                            "window last 999 999\nrisk last 1/4 -> b")
        expected = ((Fraction(3, 4), Fraction(1, 4)), "stay")
        self.assertEqual(retro.policy(model, first_only=True), expected)
        planner = LocalPlanner(model)
        with self.assertRaises(retro.SearchLimit):
            planner.decide("a", 0, {}, limits=retro.Budget(300))
        self.assertEqual(planner.decide("a", 0, {}), expected)
        expired = retro.Budget()
        expired.deadline = 0
        with self.assertRaises(retro.SearchLimit):
            planner.decide("a", 0, {}, limits=expired)
        self.assertEqual(planner.decide("a", 999, {})[1], "last")
        planner.clear()
        self.assertEqual(planner.stats["cached"], 0)

    def test_observations_snapshot_and_bounded_eviction(self):
        model = retro.load_program(ROOT / "retry.retro")
        planner = LocalPlanner(model, capacity=2)
        model.incoming["delivered"][0].costs["power"] = 95.
        for power, action in [(6, "send"), (2, "slow"), (0, None), (6, "send")]:
            self.assertEqual(planner.decide("ready", 0, {"power": power})[1], action)
            self.assertLessEqual(planner.stats["cached"], 2)
        self.assertEqual(planner.update(model)["invalidated_states"], 1)
        self.assertEqual(planner.decide("ready", 0, {"power": 6})[1], "slow")
        for bad in [{}, {"power": -1}, {"power": float("inf")}, {"power": True}, {"power": 10**500}]:
            with self.assertRaises(ValueError):
                planner.decide("ready", 0, bad)
        for state, tick in [("unknown", 0), ("ready", False), ("ready", -1), ("ready", 3)]:
            with self.assertRaises(ValueError):
                planner.decide(state, tick, {"power": 5})

    def test_incremental_rule_edit_and_reserve_invalidation(self):
        program = retro.parse("""start s
horizon 3 by
want g
resource p 8 half 30
rule assign s -> east weight 1
risk assign 1/2 -> west
rule transmit east -> g weight 1 p=2
rule relay west -> g weight 1 p=3
risk relay 1/5 -> west""")
        for base in [program, optimize(program)[0]]:
            with self.subTest(model=type(base).__name__):
                planner = LocalPlanner(base)
                power = {"p": 8.}
                self.assertEqual(planner.decide("s", 0, power)[0], (Fraction(49, 50),))
                edited = deepcopy(base)
                edited.incoming["g"][1].costs["p"] = 9.
                delta = planner.update(edited)
                self.assertEqual(delta["invalidated_states"], 2)
                self.assertGreater(delta["retained"], 0)
                before = planner.stats["evaluations"]
                self.assertEqual(planner.decide("s", 0, power), ((Fraction(1, 2),), "assign"))
                self.assertEqual(planner.stats["evaluations"] - before, 2)
                edited.reserves["g"] = {"p": 10.}
                self.assertEqual(planner.update(edited)["retained"], 0)
                self.assertEqual(planner.decide("s", 0, power)[0], (0,))
                self.assertEqual(planner.update(edited._replace(by=False))["retained"], 0)

    def test_suffix_table_reuse_and_failed_build(self):
        for n in (1, 2, 3):
            resources = "\n".join(f"resource p{i} 6 half 100" for i in range(n))
            model = retro.parse(f"""start s
horizon 1000
want g
{resources}
wait stay s
rule finish s -> g weight 1 p0=2
window finish 999 999""")
            planner = LocalPlanner(model)
            money = dict.fromkeys(model.pools, 6.)
            with self.assertRaises(retro.SearchLimit):
                planner.decide("s", 980, money, limits=retro.Budget(3))
            self.assertEqual(planner.stats["table_builds"], 0)
            self.assertEqual(planner.decide("s", 980, money, limits=retro.Budget(200)), ((1,), "stay"))
            self.assertEqual(planner.decide("s", 981, dict(money, p0=1.), limits=retro.Budget(1))[0], (0,))
            model.pools["p0"] = (3., 100.)
            self.assertTrue(planner.update(model)["tables_retained"])
            self.assertEqual(planner.stats["table_builds"], 1)
            model.pools["p0"] = (6., 1.)
            self.assertFalse(planner.update(model)["tables_retained"])
            self.assertEqual(planner.decide("s", 980, money)[0], (0,))
            self.assertEqual(planner.stats["table_builds"], 2)

    def test_integral_balance_rounding_is_preserved(self):
        model = retro.parse("start s\nwant g\nhorizon 1\nresource p 1 half 1\nrule x s -> g weight 1 p=1")
        cost = 2**53 + 1
        model.incoming["g"][0].costs["p"] = cost
        model.pools["p"] = (cost, 1)
        restored = ir.loads(ir.dumps(model))
        self.assertEqual(retro_runtime.replan(restored, "s", 0, {"p": cost})[0], "x")
        model.reserves["g"] = {"p": 1}
        planner = LocalPlanner(model)
        self.assertEqual(planner.decide("s", 0, {"p": cost+1})[0], (0,))
        self.assertEqual(planner.decide("s", 0, {"p": float(cost+1)})[0], (1,))

    def test_cost_type_edit_invalidates_decision(self):
        model = retro.parse("start s\nwant g\nhorizon 1\nresource p 1 half 1\n"
                            "rule x s -> g weight 1 p=1\nreserve g p=1")
        cost = 2**53 + 2
        model.incoming["g"][0].costs["p"] = cost
        planner = LocalPlanner(model)
        power = {"p": cost + 1}
        self.assertEqual(planner.decide("s", 0, power)[0], (0,))
        model.incoming["g"][0].costs["p"] = float(cost)
        self.assertEqual(planner.update(model)["invalidated_states"], 1)
        self.assertEqual(planner.decide("s", 0, power)[0], (1,))

    def test_handler_cannot_change_the_active_snapshot(self):
        model = retro.parse("start s\nwant g\nhorizon 2\nresource p 5 half 4\n"
                            "rule a s -> w weight 1\nrule b w -> g weight 1 p=1")
        original = deepcopy(model)
        calls = []

        def mutate(request):
            calls.append(request.action)
            model.incoming["g"][0].costs["p"] = 100.
            return retro_runtime.Outcome()

        with tempfile.TemporaryDirectory() as folder:
            journal = Path(folder) / "job.json"
            result = retro_runtime.execute(model, journal, dict(a=mutate, b=mutate))
            self.assertEqual(result["status"], "complete")
            self.assertEqual(calls, ["a", "b"])
            self.assertEqual(retro_runtime.audit(original, journal)["events"], 2)
            with self.assertRaisesRegex(ValueError, "mismatch"):
                retro_runtime.audit(model, journal)
