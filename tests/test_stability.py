import json
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import dispatch_core
import retro

ROOT = Path(__file__).resolve().parents[1]


class StabilityTests(unittest.TestCase):
    def model(self, source):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"input.retro"
            p.write_text(source, encoding="utf-8")
            conversions = {}
            program = retro.load_program(p, conversions=conversions)
            return program, conversions

    def test_boundary_report(self):
        p, report = self.model("let v = div 1 3\nparam v number\nresource p $v half 1\nstart a\nwant a\nhorizon 0")
        self.assertEqual(report["v"]["from"], "1/3")
        self.assertEqual(float.fromhex(report["v"]["binary64"]), p.pools["p"][0])
        for value in ('"2"', '7/2'):
            with self.assertRaisesRegex(ValueError, "integer"):
                self.model(f"let v = {value}\nlet q = queue a\nworklist $q\nhorizon 3\nattempt x a duration $v success 1")

    def test_frontier_display(self):
        p = retro.load_program(ROOT/"retry.retro")
        exact,_ = retro.primary_frontier(p, retro.Budget())
        _, doc,_ = retro.run_frontier(p, SimpleNamespace(epsilon=Fraction(1,20)), retro.Budget())
        self.assertEqual(doc["root_intervals"], len(exact))
        self.assertLess(doc["displayed_intervals"], len(exact))
        for level, prob in exact:
            group = next(r for r in reversed(doc["breakpoints"]) if r["minimum_initial"] <= level)
            lo, hi = map(Fraction, (group["probability"],group["upper"]))
            self.assertTrue(lo <= prob <= hi and hi-lo <= Fraction(1,20))
        self.assertIn("1 - ", retro.brief(1-Fraction(1,2**1000)))

    def test_worklist_limit(self):
        with self.assertRaisesRegex(ValueError, "exceeds 1 queue states"):
            self.model("worklimit 1 20\nlet q = queue a\nworklist $q\nhorizon 2 by\nattempt do a duration 1 success 1")

    def test_headless_report(self):
        result = subprocess.run([sys.executable, "-B", "-c",
            "import sys; sys.modules['tkinter']=None; import dispatch; "
            "assert dispatch.calculate(dispatch.DEFAULT).extra==1"], cwd=ROOT,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)
        task = dict(dispatch_core.DEFAULT, deadline="96", packing="90", departure="90", open="90", close="92",
                    truck_time="2", courier_time="4", life="160")
        plan = dispatch_core.calculate(task)
        selected = dispatch_core.model(dispatch_core.inputs(task))
        selected.pools["cold"] = plan.load, selected.pools["cold"][1]
        self.assertEqual(retro.policy(selected,engine="point",score_only=True)[0],plan.comparison[-1][1])
