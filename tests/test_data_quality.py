import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from examples.data_quality import audit

ROOT = Path(__file__).resolve().parents[1]


class DataQuality(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "readings.csv"
        self.checkpoint = self.source.with_suffix(".json")
        self.source.write_text('id,temp\n"item,1",23.5\n"item\n2",-1e-2\n', encoding="utf-8-sig")

    def run_check(self, **options):
        return audit(self.source, "temp", self.checkpoint, **options)

    def test_clean_file_and_reuse(self):
        result = self.run_check()
        self.assertEqual((result["state"], result["status"]), ("clean", "complete"))
        self.assertEqual(result["findings"], {"scope": "full", "checked": 2, "invalid": 0, "issues": []})
        self.assertEqual(self.run_check()["findings"], result["findings"])

    def test_resume_at_lower_budget(self):
        with self.source.open("a", encoding="utf8") as data:
            data.write("3,not_a_number\n")
        paused = self.run_check(sample_size=2, steps=1)
        self.assertEqual((paused["state"], paused["next_action"]), ("ready", "full_scan"))
        result = self.run_check(sample_size=2, budget=4)
        self.assertEqual((result["state"], result["status"]), ("sampled", "degraded"))
        self.assertEqual(result["findings"]["scope"], "prefix")
        self.assertEqual(result["findings"]["checked"], 2)
        events = json.loads(self.checkpoint.read_text())["events"]
        self.assertEqual([e["action"] for e in events if "action" in e], ["check_header", "sample_scan"])

    def test_defects_and_output_limit(self):
        self.source.write_text("id,temp\n1,nan\n2,\n3,4,5\n" + "4,abc\n" * 10)
        result = self.run_check()
        self.assertEqual(result["state"], "rejected")
        findings = result["findings"]
        self.assertEqual(findings["invalid"], 13)
        self.assertEqual(len(findings["issues"]), 10)
        self.assertEqual([r["reason"] for r in findings["issues"][:4]],
                         ["nonfinite", "missing_value", "wrong_field_count", "not_numeric"])

    def test_header_and_input_identity(self):
        self.source.write_text("id,score\n1,3\n")
        result = self.run_check()
        self.assertEqual(result["state"], "rejected")
        self.assertEqual(result["findings"]["error"], "missing_column")
        with self.assertRaises(ValueError):
            audit(self.source, "score", self.checkpoint)
        self.source.write_text("id,temp\n1,3\n")
        with self.assertRaises(ValueError):
            self.run_check()
        with self.assertRaisesRegex(ValueError, "conflicts"):
            audit(self.source, "temp", self.source)
        self.assertEqual(self.source.read_text(), "id,temp\n1,3\n")

    def test_cli_prefix(self):
        result = subprocess.run([sys.executable, "-B", str(ROOT/"examples"/"data_quality.py"),
                                 str(self.source), "--column", "temp", "--checkpoint", str(self.checkpoint),
                                 "--budget", "4", "--sample-size", "1"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["findings"]["checked"], 1)
