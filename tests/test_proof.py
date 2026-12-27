import copy
from fractions import Fraction
from pathlib import Path
import unittest
from unittest.mock import patch

import retro
import retro_proof as proof

ROOT = Path(__file__).resolve().parents[1]


class Certificates(unittest.TestCase):
    def test_exact_partial_and_no_planner(self):
        for filename in ("station-relay.retro","examples/double-archive.retro","examples/single-backup.retro"):
            model = retro.load_program(ROOT/filename)
            optimum = retro.policy(model,score_only=True)[0]
            for depth in range(model.horizon+1):
                cert = proof.produce(model,depth)
                with patch.object(retro,"policy",side_effect=AssertionError), patch.object(proof,"produce",side_effect=AssertionError):
                    lo,hi = proof.check(model,cert)
                self.assertTrue(lo <= optimum <= hi)
                if depth == model.horizon:
                    self.assertEqual((lo,hi),(optimum,optimum))

    def test_mutations(self):
        model = retro.parse("start a\nwant g\nhorizon 1\nresource e 4 half 2\nrule go a -> g weight 1 e=2\nrisk go 1/4 -> f\nreserve g e=1")
        original = proof.produce(model)
        self.assertEqual(proof.check(model,original),(Fraction(3,4),)*2)
        for mutate in [lambda n:n[0]["actions"]["go"][0].__setitem__(0,"1/2"),
                       lambda n:n[0]["actions"].clear(),
                       lambda n:n[0].update(lower="1",upper="1"),
                       lambda n:n[1]["balances"].__setitem__(0,4),
                       lambda n:n[0].update(choice=None)]:
            cert = copy.deepcopy(original)
            mutate(cert["nodes"])
            with self.assertRaises((ValueError,KeyError)):
                proof.check(model,cert)
        model.reserves["g"]["e"] = 2
        with self.assertRaisesRegex(ValueError,"model"):
            proof.check(model,original)

