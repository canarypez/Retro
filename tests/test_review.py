import json
import random
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import retro


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "retro.py"), *map(str,args)],
                          cwd=ROOT, capture_output=True, text=True)


class ReviewTests(unittest.TestCase):
    def test_stochastic_mass_against_forward_enumeration(self):
        for seed in range(120):
            rng = random.Random(seed)
            text = ["start a", "want b a", "horizon 3"]
            histories = [("a", (), Fraction(1))]
            actions = []
            for i in range(5):
                src, dst = rng.choices("ab", k=2)
                alt = "b" if dst == "a" else "a"
                weight = rng.randint(1, 5)
                p = Fraction(rng.randint(1, 3), 4)
                text.extend([f"rule r{i} {src} -> {dst} weight {weight}", f"risk r{i} {p} -> {alt}"])
                actions.append((src, weight, [(dst, 1-p), (alt, p)]))
            for _ in range(3):
                histories = [(dest, path+(f"r{i}[{dest}]",), mass*weight*prob)
                             for state, path, mass in histories
                             for i, (src, weight, outcomes) in enumerate(actions) if state == src
                             for dest, prob in outcomes]
            stats = {}
            answer = retro.solve(retro.parse("\n".join(text)), rng, best=True, details=stats, report_discarded=True)
            if not histories:
                self.assertIsNone(answer)
                continue
            goal = "b" if any(state == "b" for state, _, _ in histories) else "a"
            accepted = {path: mass for state, path, mass in histories if state == goal}
            self.assertEqual((answer[0], answer[2], accepted[answer[3]]), (goal, len(accepted), max(accepted.values())))
            self.assertEqual(stats["conditional_probability"], max(accepted.values()) / sum(accepted.values()))
            self.assertEqual(stats["discarded_complete_mass"], sum(m for s, _, m in histories if s != goal))

    def test_best_and_mass(self):
        result = cli("retry.retro", "--best", "--mass-report", "--json")
        data = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(data["path"], ["slow[delivered]"])
        self.assertEqual([data[k] for k in ("mass","feasible_mass","conditional_probability",
                                            "discarded_complete_mass")], ["9/10","147/80","24/49","13/80"])

    def test_sizing_budget_and_atomicity(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "small.retro"
            path.write_text("start s\nhorizon 2\nwant s\nresource p 2 half 1\nwait w s")
            for limit, code in [(3,0), (2,3)]:
                result = cli(path, "--size","p","1/2","4","--max-states",limit)
                self.assertEqual(result.returncode, code)
                if code:
                    self.assertEqual(result.stdout, "")
                    self.assertIn("at least 3", result.stderr)
                else:
                    self.assertIn("minimum_extra=0", result.stdout)

    def test_station_curve_and_explanation(self):
        program = retro.load_program(ROOT/"station-relay.retro")
        curve = []
        for power in range(12,20):
            program[0]["power"] = power,8
            curve.append(retro.policy(program,score_only=True)[0])
        self.assertEqual(curve,[Fraction(18,25)]*5+[Fraction(3,4)]+[Fraction(39,50)]*2)
        report = json.loads(cli("station-relay.retro","--size","power","39/50","30","--explain","--json").stdout)
        self.assertEqual(report["probability_one_unit_below"],"3/4")
        self.assertEqual(sum(map(Fraction,report["primary_misses"].values())),Fraction(11,50))
        self.assertTrue(any(a["resource"]=="coolant" for a in report["blocked_alternatives"]))

    def test_include_and_syntax_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"self.retro"
            path.write_text("include self.retro")
            with self.assertRaisesRegex(ValueError,"include cycle"):
                retro.load_program(path)
        for src, err in [("horizon 1\nhorizon 3.0","integer"),("rule x s -> g weight 1 fuel","POOL=AMOUNT")]:
            with self.assertRaisesRegex(ValueError,err):
                retro.parse(src)
