"""Dependency invalidation and reuse of checked compilation results."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import retro
from retro_std import cache, compiler, optimizer


ROOT = Path(__file__).resolve().parents[1]
ROUTES = """start s
want g alt
horizon 3 by
resource p 6 half 10
rule split s -> ready weight 1 p=2
risk split 1/5 -> retry
bind split dispatch
require split p=3
rule send ready -> g weight 1
window send 1 1
rule recover retry -> alt weight 1
rule lost orphan -> g weight 1"""


class BuildCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "cache"
        self.source = self.root / "main.retro"
        self.output = self.root / "compiled.rir"
        self.source.write_text("start s\nhorizon 1\nwant g\nrule go s -> g weight 1")

    def build(self, *args, **kwargs):
        return compiler.build(self.source, *args, cache_dir=self.cache, **kwargs)

    def test_check_to_compile_preserves_ir_and_skips_frontend(self):
        self.source.write_text("let fuel = div 1 3\nlet note = old_name\nresource p $fuel half 5\n"
                               "start s\nwant g\nhorizon 1\nrule go s -> g weight 1 p=0.1")
        original = self.root / "plain.rir"
        reference = compiler.build(self.source, original, optimize=True)
        self.assertNotIn("cache", reference)
        self.assertFalse(self.cache.exists())
        cold = self.build(optimize=True)
        self.assertFalse(cold["cache"]["hit"])
        conversions, diagnostics = {}, []
        with patch.object(retro, "parse_rows", side_effect=AssertionError), patch.object(
                compiler, "inspect_plan", side_effect=AssertionError):
            warm = self.build(self.output, conversions, diagnostics, optimize=True)
        self.assertTrue(warm["cache"]["hit"])
        self.assertEqual(warm["query"], "compile")
        self.assertEqual(warm["output"], str(self.output))
        self.assertEqual(warm["optimization"], cold["optimization"])
        self.assertEqual(self.output.read_bytes(), original.read_bytes())
        self.assertIn("fuel", conversions)
        self.assertEqual(diagnostics, reference["warnings"])
        self.assertIn("Legacy", diagnostics[0])
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.build(self.output, optimize=True)
        self.assertEqual(self.output.read_bytes(), original.read_bytes())
        self.assertNotIn("output", self.build(optimize=True))

    def test_nested_include_same_size_and_timestamp_then_deletion(self):
        included = self.root / "constants.retro"
        included.write_text("let ticks = 1")
        (self.root / "middle.retro").write_text("include constants.retro\nhorizon $ticks")
        self.source.write_text("include middle.retro\nstart s\nwant g\nrule go s -> g weight 1")
        first = self.build()
        self.assertEqual(first["cache"]["dependencies"], 3)
        self.assertTrue(self.build()["cache"]["hit"])
        stat = included.stat()
        included.write_text("let ticks = 2")
        os.utime(included, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        second = self.build()
        self.assertFalse(second["cache"]["hit"])
        self.assertNotEqual(first["model_sha256"], second["model_sha256"])
        self.assertIsNone(second["earliest_ticks"]["g"])
        included.unlink()
        with self.assertRaises(FileNotFoundError):
            self.build()
        included.write_text("include main.retro")
        with self.assertRaisesRegex(ValueError, "include cycle"):
            self.build()

    def test_standard_module_content_and_deduplication(self):
        module = self.root / "core.retro"
        self.source.write_text("include std:core\ninclude std:core\nstart s\nwant s\nhorizon $ticks")
        with patch("importlib.resources.files", return_value=self.root):
            module.write_text("let ticks = 1")
            first = self.build()
            self.assertEqual(first["cache"]["dependencies"], 2)
            self.assertTrue(self.build()["cache"]["hit"])
            module.write_text("let ticks = 2")
            second = self.build()
            self.assertFalse(second["cache"]["hit"])
            self.assertNotEqual(first["model_sha256"], second["model_sha256"])

    def test_cache_miss_parses_the_hashed_snapshot(self):
        text = self.source.read_text()

        def change_after_lookup(*args):
            self.source.write_text(text.replace("weight 1", "weight 2"))
            return None

        with patch.object(cache, "read_entry", side_effect=change_after_lookup):
            self.build(self.output)
        self.assertEqual(retro.load_program(self.output).incoming["g"][0].weight, 1)
        self.assertFalse(self.build()["cache"]["hit"])
        self.source.write_text(text)
        self.assertTrue(self.build()["cache"]["hit"])

    def test_inputs_flags_version_and_reversion(self):
        first = self.build()
        self.assertEqual(first["schema"], 1)
        optimized = self.build(optimize=True)
        self.assertEqual(optimized["schema"], 2)
        self.assertFalse(optimized["cache"]["hit"])
        for name in ("SEMANTICS", "__version__"):
            with patch.object(retro, name, "future"):
                self.assertFalse(self.build()["cache"]["hit"])
        source = self.source.read_text()
        self.source.write_text(source.replace("weight 1", "weight 2"))
        self.assertFalse(self.build()["cache"]["hit"])
        self.source.write_text(source)
        self.assertTrue(self.build()["cache"]["hit"])

    def test_reuses_only_timing_on_resource_or_action_edits(self):
        self.source.write_text(ROUTES)
        with patch.object(optimizer, "reachability", wraps=optimizer.reachability) as walk:
            cold = self.build(optimize=True)
            self.assertFalse(cold["cache"]["timing_hit"])
            walk.assert_called_once()
        self.assertIsNone(self.build(optimize=True)["cache"]["timing_hit"])
        self.assertTrue(self.build()["cache"]["timing_hit"])
        for i, (old, new) in enumerate([
                ("p 6 half", "p 1 half"), ("weight 1 p", "weight 3 p"),
                ("1/5", "1/4"), ("p=3", "p=4"), ("dispatch", "upload"),
                ("p=2", "p=8"), ("half 10", "half 5")]):
            with self.subTest(change=old):
                self.source.write_text(ROUTES.replace(old, new))
                output = self.root / f"edit-{i}.rir"
                with patch.object(optimizer, "reachability", side_effect=AssertionError), patch.object(
                        optimizer, "verify", wraps=optimizer.verify) as verify:
                    edited = self.build(output, optimize=True)
                    verify.assert_called_once()
                status = edited.pop("cache")
                self.assertFalse(status["hit"])
                self.assertTrue(status["timing_hit"])
                self.assertNotEqual(cold["model_sha256"], edited["model_sha256"])
                self.assertEqual(cold["earliest_ticks"], edited["earliest_ticks"])
                self.assertEqual(edited["optimization"]["removed_actions"], ["lost"])
                data = output.read_bytes()
                fresh = self.root / f"fresh-{i}.rir"
                reference = compiler.build(self.source, fresh, optimize=True)
                self.assertEqual(edited["handlers"], reference["handlers"])
                self.assertEqual(data, fresh.read_bytes())

    def test_timing_invalidation_on_structural_edits(self):
        self.source.write_text(ROUTES)
        self.build()
        for old, new in [("window send 1", "window send 0"), ("send 1 1", "send 0 0"),
                         ("1/5 -> retry", "1/5 -> orphan"), ("-> ready", "-> orphan"),
                         ("start s", "start retry"), ("3 by", "2 by"), ("3 by", "3 exactly"),
                         ("want g alt", "want alt g"), ("rule recover", "rule retry_send"),
                         ("dispatch", "dispatch\nduration split 2")]:
            with self.subTest(change=new):
                self.source.write_text(ROUTES.replace(old, new))
                result = self.build()
                self.assertFalse(result.pop("cache")["timing_hit"])
                self.assertEqual(result, compiler.build(self.source))

    def test_corrupt_timing_is_recomputed_on_edit(self):
        self.source.write_text(ROUTES)
        self.build()
        entry, = (self.cache / "timing").glob("*.json")
        cache.write_entry(self.cache, "timing", entry.stem,
                          dict(arrivals={"g": 1 << 101, "alt": 0}, enabled=["unknown"]))
        self.source.write_text(ROUTES.replace("dispatch", "publish"))
        report = self.build()
        self.assertFalse(report["cache"]["timing_hit"])
        self.assertEqual(report["earliest_ticks"], {"g": 2, "alt": 2})

    def test_corruption_and_invalid_ir_rebuild(self):
        first = self.build()
        key = first["cache"]["key"]
        entry = self.cache / "build" / (key + ".json")
        entry.write_bytes(b"{")
        self.assertFalse(self.build()["cache"]["hit"])
        payload = cache.read_entry(self.cache, "build", key)
        payload["plan"] = "invalid IR"
        cache.write_entry(self.cache, "build", key, payload)
        repaired = self.build(self.output)
        self.assertFalse(repaired["cache"]["hit"])
        self.assertTrue(self.build()["cache"]["hit"])
        self.assertEqual(retro.load_program(self.output), retro.load_program(self.source))

    def test_external_metadata_stays_local_to_call(self):
        first = self.build(self.output, diagnostics=["caller only"])
        self.assertEqual(first["warnings"], ["caller only"])
        self.assertEqual(json.loads(self.output.read_text())["diagnostics"], ["caller only"])
        diagnostics = []
        fresh = self.root / "clean.rir"
        warm = self.build(fresh, diagnostics=diagnostics)
        self.assertTrue(warm["cache"]["hit"])
        self.assertEqual(warm["warnings"], [])
        self.assertEqual(json.loads(fresh.read_text())["diagnostics"], [])
        self.source = self.output
        self.assertFalse(self.build()["cache"]["hit"])
        self.assertEqual(self.build()["warnings"], ["caller only"])
        self.source.write_bytes(fresh.read_bytes())
        self.assertFalse(self.build()["cache"]["hit"])
        self.assertEqual(self.build()["warnings"], [])

    def test_cached_expressions_still_cannot_emit_a_plan(self):
        self.source.write_text("let name = legacy\nemit name")
        first = self.build()
        self.assertEqual(first["kind"], "expressions")
        self.assertIsNone(first["cache"]["timing_hit"])
        diagnostics = []
        self.assertTrue(self.build(diagnostics=diagnostics)["cache"]["hit"])
        self.assertEqual(diagnostics, first["warnings"])
        with self.assertRaisesRegex(ValueError, "planning model"):
            self.build(self.output)
        self.assertFalse(self.output.exists())

    def test_cli_reuses_optimized_build_across_processes(self):
        def run(*args):
            process = subprocess.run([sys.executable, "-B", str(ROOT / "retro.py"), str(self.source),
                                      "--cache-dir", str(self.cache), "--optimize", "--json", *args],
                                     text=True, capture_output=True, check=True)
            return json.loads(process.stdout)

        first = run("--check")
        second = run("--compile", str(self.output))
        self.assertFalse(first["cache"]["hit"])
        self.assertTrue(second["cache"]["hit"])
        self.assertEqual(first["model_sha256"], second["model_sha256"])
        self.assertTrue(compiler.verify_build(self.source, self.output)["verified"])
