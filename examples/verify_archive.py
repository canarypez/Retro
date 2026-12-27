"""Reproduce the cold-reserve decision and a separate search-scaling experiment."""
from fractions import Fraction
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import retro


def compare_routes():
    model = retro.load_program(ROOT / "examples/archive-transfer.retro")
    expected = {14: (Fraction(3, 4), Fraction(19, 20), Fraction(19, 20)),
                15: (Fraction(3, 4), Fraction(19, 20), Fraction(79, 80))}
    for initial, row in expected.items():
        results = []
        for excluded in ("courier", "scheduled", None):
            incoming = {dst: [r for r in rules if r.name != excluded]
                        for dst, rules in model.incoming.items()}
            variant = model._replace(incoming=incoming, pools={"cold": (initial, 160)})
            # Independent point solver checks the threshold engine on this case.
            prob, = retro.policy(variant, score_only=True)
            assert (prob,) == retro.policy(variant, score_only=True, engine="point")
            results.append(prob)
        assert tuple(results) == row
        print(f"cold={initial} scheduled_only={results[0]} courier_only={results[1]} adaptive={results[2]}")


def compare_engines():
    for horizon in (12, 96, 1000):
        model = retro.parse(f"start s\nhorizon {horizon}\nwant s\nresource p 100000 half 1000\n"
                            + "\n".join(f"rule r{i} s -> s weight 1 p={i}" for i in (1, 2, 3)))
        curve, pairs = retro.primary_frontier(model, retro.Budget(25000, 8))
        assert curve[-1][1] == 1 and pairs == horizon + 1
        print(f"horizon={horizon} state_tick_pairs={pairs} root_intervals={len(curve)}")
        if horizon == 12:
            try:
                retro.policy(model, score_only=True, engine="point", limits=retro.Budget(25000, 8))
            except retro.SearchLimit as exc:
                print(f"point solver at horizon 12: {exc}")
            else:
                raise AssertionError("expected point solver to exceed its evaluation budget")


if __name__ == "__main__":
    compare_routes()
    compare_engines()
