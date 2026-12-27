"""Compare full balance keys and shared continuations on identical planning tasks."""
import json
from pathlib import Path
import sys
import time
import tracemalloc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import retro
from retro_scale import Planner


def pipeline(count):
    # Each module spends its own quota. Its unused balance expires at the exit.
    lines = ["component transfer pool",
             "rule fast entry -> success weight 1 %pool=2",
             "risk fast 1/5 -> failure",
             "rule cheap entry -> success weight 1 %pool=1",
             "risk cheap 1/4 -> failure", "end", "start s0",
             f"want s{count}", f"horizon {count}"]
    for i in range(count):
        lines.append(f"resource q{i} 4 half 100")
        lines.append(f"use t{i} transfer s{i} s{i+1} failed q{i}")
    return retro.parse("\n".join(lines))


def measure(name, model, share, stages):
    tracemalloc.start()
    start = time.perf_counter()
    solver = Planner(model,share=share)
    for steps in stages:
        lo,hi = solver.refine(steps)
        elapsed = time.perf_counter() - start
        peak = tracemalloc.get_traced_memory()[1]
        print(json.dumps(dict(case=name, share=share, seconds=elapsed, peak_bytes=peak,
                              expanded=solver.expanded, states=len(solver.nodes), hits=solver.hits,
                              lower=retro.rational_text(lo), upper=retro.rational_text(hi),
                              gap=retro.rational_text(hi-lo))))
    tracemalloc.stop()
    return lo,hi


if __name__ == "__main__":
    for name, model, stages in [
        ("relay", retro.load_program(ROOT/"station-relay.retro"), [31,100]),
        ("release", retro.load_program(ROOT/"examples/release-pipeline.retro"), [5,500]),
        ("pipeline", pipeline(10), [10,2000])
    ]:
        base = measure(name,model,False,stages)
        shared = measure(name,model,True,stages)
        if base != shared or base[0] != base[1]:
            raise RuntimeError(f"unresolved or inconsistent final bounds for {name}")

    from fractions import Fraction
    expected = Fraction(4,5)**100
    if measure("pipeline-100",pipeline(100),True,[25,75]) != (expected,expected):
        raise RuntimeError("100-stage result disagrees with independent product")
