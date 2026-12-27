"""Count exact point-policy score evaluations before and after optimization."""
from fractions import Fraction
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import retro
from retro_std.optimizer import optimize
from benchmark_scale import pipeline


def regions(count):
    # Each region has its own dispatch and retry actions, with identical odds.
    # No resources are declared, isolating the effect of sharing state scores.
    lines = ["start queued", "want sent delayed", "horizon 3 by"]
    for i in range(count):
        lines.extend([f"rule route_{i} queued -> region_{i} weight 1",
                      f"rule send_{i} region_{i} -> sent weight 1",
                      f"risk send_{i} 1/4 -> retry_{i}",
                      f"rule resend_{i} retry_{i} -> sent weight 1",
                      f"risk resend_{i} 1/5 -> delayed"])
    return retro.parse("\n".join(lines))


def measure(model):
    limits = retro.Budget.for_horizon(model.horizon)
    scores = retro.policy(model, score_only=True, limits=limits)
    return scores, limits.states


def compare(name, model, expected):
    optimized, _ = optimize(model)
    reference, before = measure(model)
    result, after = measure(optimized)
    if reference != result or result != expected:
        raise RuntimeError(f"{name} scores disagree: {reference}, {result}, expected {expected}")
    if after >= before:
        raise RuntimeError(f"{name} did not reduce score evaluations: {before} -> {after}")
    scores = {goal: retro.rational_text(p) for goal, p in zip(model.levels, result)}
    print(json.dumps(dict(case=name, scores=scores, original_states=before, optimized_states=after)))


if __name__ == "__main__":
    compare("pipeline-10", pipeline(10), (Fraction(4, 5) ** 10,))
    compare("regions-16", regions(16), (Fraction(19, 20), Fraction(1, 20)))
