"""End-to-end coverage for optimized plans and the independent verifier."""
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest

import retro
import retro_proof
import retro_runtime
from retro_scale import Planner
from retro_std import ir, optimizer
from retro_std.compiler import build, verify_build
from retro_std.model import history_scale, stochastic

ROOT = Path(__file__).resolve().parents[1]
ROUTES = ROOT / "examples/optimized-routes.retro"


class OptimizedPlans(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name) / "routes.rir"
        self.source = Path(temp.name) / "source.retro"

    def cli(self, *args, code=0):
        run = subprocess.run([sys.executable, "-B", str(ROOT / "retro.py"), *map(str, args), "--json"],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, code, run.stderr or run.stdout)
        result = json.loads(run.stdout)
        self.assertEqual(result["exit_code"], code)
        return result

    def test_opt_in_build_check_verify_and_replay(self):
        self.assertEqual(build(ROUTES)["schema"], 1)
        result = self.cli(ROUTES, "--check", "--optimize")
        report = self.cli(ROUTES, "--compile", self.output, "--optimize")
        self.assertEqual(report["schema"], 2)
        changes = report["optimization"]
        self.assertEqual(result["optimization"], changes)
        self.assertEqual(changes["removed_actions"], ["express", "offsite"])
        self.assertEqual(changes["folded_expressions"], 2)
        self.assertEqual(changes["shared_states"], 1)
        self.assertEqual(changes["verification"]["state_tick_pairs"], 6)
        self.assertTrue(self.cli(ROUTES, "--verify-optimization", self.output)["verified"])
        self.assertEqual(self.cli(ROUTES, "--policy"), self.cli(self.output, "--policy"))
        self.assertIn("requires", self.cli(ROUTES, "--optimize", code=2)["error"])
        model = retro.load_program(self.output)
        self.assertEqual(ir.dumps(model), self.output.read_text(encoding="utf8"))
        for outcome, region in [("success", "east"), ("failure", "west")]:
            journal = self.output.with_name(region + ".json")
            pending = retro_runtime.manual(model, journal)
            job = retro_runtime.manual(model, journal, report=(pending["operation_id"], outcome))
            self.assertEqual(job["handler"], "send_" + region)
            self.assertEqual(retro_runtime.audit(model, journal)["state"], region)
        cert = retro_proof.produce(model)
        self.assertEqual(retro_proof.check(model, cert), (Fraction(4, 5),) * 2)
        with self.assertRaises(ValueError):
            retro_proof.check(retro.load_program(ROUTES), cert)

    def test_artifact_can_be_valid_but_semantically_different(self):
        source = retro.load_program(ROUTES)
        model, _ = optimizer.optimize(source)
        for change, expected in [("delete", "reachable action"), ("rebind", "changed"),
                                 ("reorder", "reordered"), ("risk", "changed")]:
            candidate = deepcopy(model)
            rows = candidate.incoming["checking"]
            if change == "delete":
                rows.pop()
            elif change == "rebind":
                rows[1].handler = "send_east"
            elif change == "reorder":
                rows.reverse()
            else:
                candidate.incoming["east"][0].risk = (Fraction(1, 3), "west")
            self.output.write_text(ir.dumps(candidate))
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, expected):
                verify_build(ROUTES, self.output)
        source = retro.parse("resource x 0 half 1\nstart s\nhorizon 0\nwant s")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            optimizer.verify(source, source._replace(pools={"x": (-0., 1.)}))

    def test_removed_risk_preserves_explanations_and_sampling(self):
        for weight, expected in [("1/7", 35), ("1e-1500", None)]:
            self.source.write_text(f"""start s
want g
horizon 1
rule one s -> g weight 1
rule two s -> g weight 2
rule never s -> g weight {weight}
risk never 1/5 -> miss
window never 1 1""")
            artifact = self.output.with_name(weight.replace("/", "_") + ".rir")
            build(self.source, artifact, optimize=True)
            model = retro.load_program(artifact)
            self.assertTrue(stochastic(model))
            self.assertEqual(history_scale(model), expected)
            self.assertEqual(self.cli(self.source, "--explain"), self.cli(artifact, "--explain"))
            self.assertEqual(self.cli(self.source, "--seed", "7"), self.cli(artifact, "--seed", "7"))
            self.assertTrue(verify_build(self.source, artifact)["verified"])

    def test_edited_weights_and_malformed_options(self):
        source = retro.parse("start s\nwant g\nhorizon 1\nrule go s -> g weight 1")
        model, _ = optimizer.optimize(source)
        rule = model.incoming["g"][0]
        rule.weight = Fraction(1, 3)
        rule.risk = (Fraction(1, 2), "miss")
        info = {}
        retro.solve(model, random.Random(0), details=info)
        self.assertEqual(info["mass"], Fraction(1, 6))
        self.assertEqual(history_scale(ir.loads(ir.dumps(model))), 6)
        self.assertTrue(stochastic(model))
        for key, value in [("history_scale", "0x4"), ("history_scale", True),
                           ("history_scale", "0x0"), ("source_stochastic", False)]:
            doc = json.loads(ir.dumps(model))
            del doc["sha256"]
            doc["optimization"][key] = value
            doc["sha256"] = ir._digest(doc)
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                ir.loads(json.dumps(doc))

    def test_no_synthetic_balance_charge(self):
        source = retro.parse("start s\nwant g\nhorizon 1\nresource x 4 half 3\nrule go s -> g weight 1")
        model, _ = optimizer.optimize(source)
        self.assertEqual(retro.policy(model, limits=retro.Budget(2)), retro.policy(source))

    def test_shared_scalar_and_pareto_frontiers_and_incremental_bounds(self):
        for count in (1, 2, 3):
            pools = "\n".join(f"resource p{i} 8 half 20" for i in range(count))
            source = retro.parse(f"""start s
horizon 12 by
want g
{pools}
rule split s -> a weight 1
risk split 1/3 -> b
rule left a -> g weight 1 p0=1
risk left 1/4 -> a
rule right b -> g weight 2 p0=1
risk right 1/4 -> b""")
            model, _ = optimizer.optimize(source)
            base, reduced = retro.Budget(), retro.Budget()
            with self.subTest(pools=count):
                self.assertEqual(retro.policy(model, limits=reduced), retro.policy(source, limits=base))
                self.assertLess(reduced.states, base.states)
                full, shared = Planner(model, share=False), Planner(model)
                self.assertEqual(full.refine(100), shared.refine(100))
                self.assertLess(len(shared.nodes), len(full.nodes))
                self.assertEqual(shared.nodes[0].choice, "split")
                if count == 1:
                    tables = {}
                    curve, rows = retro.primary_frontier(model, retro.Budget(), tables=tables)
                    self.assertEqual((curve, rows), retro.primary_frontier(source, retro.Budget()))
                else:
                    tables = retro.pareto_tables(model, retro.Budget())
                    self.assertEqual(tables, retro.pareto_tables(source, retro.Budget()))
                self.assertIs(tables[1, "a"], tables[1, "b"])
