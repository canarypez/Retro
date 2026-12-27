"""Compiler integration across the language, planning tools and live sessions."""
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import retro
import retro_proof
import retro_runtime
from retro_query import compile_frontier
from retro_scale import Planner
from retro_std.compiler import build

ROOT = Path(__file__).resolve().parents[1]


class Compiler(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.source = self.directory / "main.retro"
        self.output = self.directory / "model.rir"

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-B", str(ROOT / "retro.py"), *map(str, args), "--json"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        doc = json.loads(result.stdout)
        self.assertEqual(doc["exit_code"], code)
        return doc

    def test_cross_tool_session_and_replay(self):
        source = ROOT / "examples/typed-delivery.retro"
        report = self.cli(source, "--compile", self.output)
        self.assertEqual(report["handlers"], ["ship"])
        self.assertEqual(report["values"]["order"], "Parcel")
        self.assertEqual(report["earliest_ticks"], {"delivered": 1, "delayed": 2})
        original = retro.load_program(source)
        checkpoint = self.directory / "job.json"
        first = retro_runtime.manual(original, checkpoint)
        certificate = retro_proof.produce(original)
        with patch.object(retro, "parse_rows", side_effect=AssertionError):
            compiled = retro.load_program(self.output)
        score = Fraction(19, 20)
        self.assertEqual(retro_proof.check(compiled, certificate), (score, score))
        self.assertEqual(compile_frontier(compiled).bounds({"power":9}), (score, score))
        self.assertEqual(Planner(compiled).refine(10), (score, score))
        retry = retro_runtime.manual(compiled, checkpoint, report=(first["operation_id"],"failure"))
        self.assertEqual(retry["handler"], "ship")
        self.assertEqual(retry["next_action"], "retry_delivery")
        retro_runtime.manual(compiled, checkpoint, report=(retry["operation_id"],"success"))
        self.assertEqual(retro_runtime.audit(original, checkpoint)["state"], "delivered")
        self.assertEqual(self.cli(source, "--policy"), self.cli(self.output, "--policy"))

    def test_includes_and_metadata_survive_source_removal(self):
        include = self.directory / "initial.retro"
        include.write_text("let fuel = div 1 3\nresource p $fuel half 4")
        self.source.write_text("include initial.retro\nstart a\nwant b\nhorizon 1\nrule go a -> b weight 2 p=0.1")
        full = self.cli(self.source, "--best")
        report = build(self.source, self.output)
        self.assertEqual(report["resources"], ["p"])
        include.unlink()
        self.source.unlink()
        self.assertEqual(full, self.cli(self.output, "--best"))
        self.assertEqual(self.cli(self.output, "--check")["model_sha256"], report["model_sha256"])
        self.assertIn("fuel", full["conversion"])
        self.assertIn("expression outputs", self.cli(self.output, "--eval", code=2)["error"])

    def test_no_search_or_accidental_overwrite(self):
        self.source.write_text("start s\nhorizon 3\nwant g\nrule go s -> g weight 1\nwindow go 2 2")
        with patch.object(retro, "policy", side_effect=AssertionError), patch.object(
                retro, "solve", side_effect=AssertionError):
            report = build(self.source, self.output)
        self.assertIsNone(report["earliest_ticks"]["g"])
        self.assertEqual(len(report["warnings"]), 2)
        before = self.output.read_bytes()
        with self.assertRaisesRegex(ValueError, "already exists"):
            build(self.source, self.output)
        self.assertEqual(self.output.read_bytes(), before)
        self.source.write_text("start s\nhorizon 3\nwant g\nwait w s\nrule go s -> g weight 1\nwindow go 2 2")
        self.assertEqual(build(self.source)["earliest_ticks"]["g"], 3)

    def test_early_and_deferred_type_errors(self):
        self.source.write_text('fn unused a = if (eq 0 0) 1 (add $a "wrong")\nlet value = 3')
        report = self.cli(self.source, "--compile", self.output, code=2)
        self.assertIn("main.retro:1", report["error"])
        self.assertFalse(self.output.exists())
        for source, message in [
            ("signature half number -> integer\nfn half x = div $x 2\nlet a = half 3", "result requires integer"),
            ("signature half integer -> number\nfn half x = div $x 2\nlet a = half (div 3 2)",
             "argument x requires integer"),
            ("signature f text -> bool\nsignature f text -> bool", "duplicate signature"),
            ("component unused p\nrule go entry -> success weight %missing\nend",
             "unknown component parameter"),
        ]:
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, message):
                retro.parse(source, type_info={})
        self.assertEqual(build(ROOT / "retro_std/planning.retro")["kind"], "library")
        self.assertEqual(build(ROOT / "examples/collections.retro")["kind"], "expressions")
