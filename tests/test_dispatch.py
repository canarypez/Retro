import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import dispatch


class DispatchTests(unittest.TestCase):
    def plan(self, **overrides):
        return dispatch.calculate({**dispatch.DEFAULT, **overrides})

    def test_handoff_sheet(self):
        plan = self.plan()
        self.assertEqual(plan.extra, 1)
        self.assertEqual(plan.comparison[-1], (Fraction(19, 20), Fraction(79, 80)))
        returned = next(n for n in plan.nodes if n["state"] == "returned")
        self.assertIn("调用备用专车", plan.step(returned["id"])[0])
        self.assertIn("+0.034", plan.report())

    def test_capacity_and_common_failure(self):
        self.assertIsNone(self.plan(capacity="14").extra)
        plan = self.plan(backup_pct="40")
        self.assertIsNone(plan.extra)
        self.assertEqual(plan.comparison[-1][1], Fraction(19, 20))
        self.assertEqual(self.plan(target="90").extra, 0)

    def test_windows_and_validation(self):
        self.assertEqual(self.plan(packing="481").comparison[-1][1], 0)
        self.assertEqual(self.plan(direct_pct="100").comparison[-1][0], 1)
        with self.assertRaises(ValueError):
            self.plan(open="470")
        with self.assertRaises(ValueError):
            self.plan(cold="nan")
