"""Check exact decisions and count point evaluations over a series of observations."""
from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import retro
from retro_query import compile_frontier
from retro_std.compiler import build
from retro_std.local import LocalPlanner


def main():
    source = ROOT / "examples/edge-sync.retro"
    with TemporaryDirectory() as directory:
        first = build(source, cache_dir=directory, optimize=True)
        target = Path(directory) / "sync.rir"
        second = build(source, target, cache_dir=directory, optimize=True)
        if first["cache"]["hit"] or not second["cache"]["hit"]:
            raise RuntimeError("expected the check to supply the compiled plan")
        model = retro.load_program(target)
        relay = retro.load_program(ROOT / "station-relay.retro")
        cold = compile_frontier(relay, cache_dir=directory)
        hot = compile_frontier(relay, cache_dir=directory)
        if not hot.cache_hit or cold.points != hot.points:
            raise RuntimeError("cached thresholds differ")
        print(json.dumps(dict(build_hit=second["cache"]["hit"], frontier_work=cold.work_units,
                              repeated_frontier_work=hot.work_units)))

    shared = LocalPlanner(model)
    baseline = 0
    observations = 0
    balances = {k: initial for k, (initial, _) in model.pools.items()}
    sleep = model.incoming["waiting"][0]
    # Use the interpreter's tick-by-tick decay, including every binary64 rounding.
    for tick in range(998):
        if tick % 25 == 0 or tick == 997:
            fresh = LocalPlanner(model)
            expected = fresh.decide("waiting", tick, balances)
            current = shared.decide("waiting", tick, balances)
            if current != expected or current[0] != (Fraction(17, 20), Fraction(3, 20)):
                raise RuntimeError(f"inconsistent decision at tick {tick}")
            baseline += fresh.stats["evaluations"]
            observations += 1
        if tick < 997:
            balances = retro.advance(sleep, balances, model.pools)

    after = retro.advance(model.incoming["east"][0], balances, model.pools)
    normal = shared.decide("west", 998, after)
    reused = shared.stats["evaluations"]
    reduced = shared.decide("west", 998, dict(after, power=2.))
    if normal[1] != "full_west" or reduced != ((0, 1), "compact_west") or reused >= baseline:
        raise RuntimeError("unexpected planning or fallback result")
    print(json.dumps(dict(observations=observations, fresh_evaluations=baseline,
                          reused_evaluations=reused, before=normal[1], after=reduced[1],
                          extra_evaluations=shared.stats["evaluations"] - reused)))


if __name__ == "__main__":
    main()
