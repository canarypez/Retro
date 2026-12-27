import json
import math
from pathlib import Path
import sys
import unittest

import retro
import retro_proof
from retro_std import ir


ROOT = Path(__file__).resolve().parents[1]


class PlanningIR(unittest.TestCase):
    def test_compiled_models_match_source(self):
        for name in ("station-relay.retro", "examples/double-archive.retro",
                     "examples/release-pipeline.retro", "examples/data_quality.retro",
                     "examples/backup-window.retro"):
            with self.subTest(name=name):
                model = retro.load_program(ROOT / name)
                encoded = ir.dumps(model)
                restored = ir.loads(encoded)
                self.assertEqual(restored, model)
                self.assertEqual(list(restored.pools), list(model.pools))
                self.assertEqual(list(restored.incoming), list(model.incoming))
                self.assertEqual(ir.dumps(restored), encoded)
                self.assertEqual(retro.policy(restored), retro.policy(model))
                proof = retro_proof.produce(model)
                self.assertEqual(retro_proof.check(restored, proof)[0],
                                 retro.policy(model, score_only=True)[0])

    def test_extreme_quantities_and_rationals(self):
        program = retro.parse("""start a
want b
horizon 1
resource tiny 5e-324 half 1
resource unused -0.0 half 5
rule go a -> b weight 1e5000 tiny=5e-324
risk go 1e-5100 -> c
bind go copy_item""")
        wire = ir.dumps(program)
        restored = ir.loads(wire)
        self.assertEqual(restored, program)
        self.assertEqual(restored.pools["unused"][0].hex(), "-0x0.0p+0")
        self.assertEqual(restored.pools["tiny"][0], math.nextafter(0, 1))
        self.assertEqual(ir.dumps(restored), wire)

    @unittest.skipUnless(hasattr(sys, "set_int_max_str_digits"), "Host has no decimal limit")
    def test_custom_decimal_limit(self):
        model = retro.parse("start a\nwant b\nhorizon 1\nrule go a -> b weight 1e850")
        encoded = ir.dumps(model)
        original = sys.get_int_max_str_digits()
        try:
            sys.set_int_max_str_digits(640)
            self.assertEqual(ir.dumps(ir.loads(encoded)), encoded)
        finally:
            sys.set_int_max_str_digits(original)

    def test_impossible_compiled_guard(self):
        model = retro.parse("""component test
rule try entry -> success weight 1
ensures success p=1
end
resource p 8 half 0.0001
start a
want b
horizon 1
use unit test a b f""")
        loaded = ir.loads(ir.dumps(model))
        self.assertEqual(loaded.incoming["b"][0].guards["p"], math.inf)
        self.assertEqual(retro.policy(loaded, score_only=True), (0,))

    def test_reports_commit_only_after_validation(self):
        model = retro.parse("start s\nhorizon 0\nwant s")
        report = {"v": {"from": "1/3", "to": 1/3, "binary64": (1/3).hex()}}
        messages = ["legacy name"]
        text = ir.dumps(model, conversions=report, diagnostics=messages)
        conversions, diagnostics = {}, []
        with self.assertRaisesRegex(ValueError, "checksum"):
            ir.loads(text.replace("legacy name", "changed"), conversions=conversions,
                     diagnostics=diagnostics)
        self.assertEqual((conversions, diagnostics), ({}, []))
        ir.loads(text, conversions=conversions, diagnostics=diagnostics)
        self.assertEqual((conversions, diagnostics), (report, messages))

    def test_invalid_python_edits_are_rejected_before_serialization(self):
        model = retro.load_program(ROOT / "retry.retro")
        model.incoming["delivered"][0].ticks = 0
        with self.assertRaisesRegex(ValueError, "duration"):
            ir.dumps(model)

    def test_validation_beyond_checksum(self):
        model = retro.parse("start a\nwant b\nhorizon 2\nresource x 1 half 3\n"
                            "rule go a -> b weight 1 x=1\nrisk go 1/2 -> a")
        wire = ir.dumps(model)
        bad_fields = [
            ("header", {"schema": True}), ("header", {"semantics": "future"}),
            ("header", {"horizon": False}), ("header", {"by": "true"}),
            ("header", {"reserves": {"c": {"x": 1}}}),
            ("header", {"model_sha256": "0"*64}), ("header", {"extra": 1}),
            ("rule", {"costs": {"x": "inf"}}), ("rule", {"ticks": 0}),
            ("rule", {"guards": {"unknown": 1}}), ("rule", {"weight": "0"}),
            ("rule", {"weight": "1/0"}), ("rule", {"window": [2,1]}),
            ("rule", {"handler": "bad/path"}), ("rule", {"source": "two names"}),
            ("rule", {"risk": {"probability": "1/2", "target": "b"}}),
            ("rule", {"risk": {"probability": "1", "target": "a"}}),
            ("pool", {"half_life": 0}), ("pool", {"initial": "nan"}),
        ]
        for kind, patch in bad_fields:
            with self.subTest(kind=kind, patch=patch):
                doc = json.loads(wire)
                del doc["sha256"]
                target = {"header": doc, "rule": doc["rules"][0], "pool": doc["pools"][0]}
                target[kind].update(patch)
                doc["sha256"] = ir._digest(doc)
                with self.assertRaises(ValueError):
                    ir.loads(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "duplicate IR key"):
            ir.loads('{"format":"retro-ir","format":"retro-ir"}')
        with self.assertRaises(ValueError):
            ir.dumps(retro.parse("let x = 3\nemit x"))
