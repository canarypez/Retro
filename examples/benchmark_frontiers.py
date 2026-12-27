"""Run from a source checkout with python examples/benchmark_frontiers.py."""
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import retro
from retro_query import compile_frontier


def main():
    lines = ["start s", "want g", "horizon 10 by", "resource p 40 half 10000",
             "resource q 40 half 10000"]
    for i, (p,q,risk) in enumerate([(1,9,"1/2"), (9,1,"1/3"), (5,5,"1/4")]):
        lines += [f"rule r{i} s -> g weight 1 p={p} q={q}", f"risk r{i} {risk} -> s"]
    dense = retro.parse("\n".join(lines))
    for name, program, epsilon in [
        ("relay", retro.load_program(ROOT/"station-relay.retro"), 0),
        ("release", retro.load_program(ROOT/"examples/release-pipeline.retro"), 0),
        ("dense", dense, 0), ("dense-bounded", dense, 1e-6)
    ]:
        start = time.perf_counter()
        index = compile_frontier(program, epsilon=epsilon, limits=retro.Budget(2000000,60))
        print(json.dumps(dict(case=name, seconds=time.perf_counter()-start,
                              work_units=index.work_units, points=len(index.points))))


if __name__ == "__main__":
    main()
