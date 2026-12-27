"""Common compiled planning representation used by the frontend, solvers and runtime."""
from dataclasses import dataclass, field
from fractions import Fraction
import math
from typing import NamedTuple


class Program(NamedTuple):
    pools: dict
    incoming: dict
    start: str
    levels: list
    horizon: int
    reserves: dict
    by: bool = False


@dataclass
class Rule:
    name: str
    source: str
    target: str
    weight: Fraction
    costs: dict
    ticks: int = 1
    guards: dict = field(default_factory=dict)
    gains: dict = field(default_factory=dict)
    risk: tuple | None = None
    window: tuple = (0, 1000)
    handler: str | None = None

    def available(self, tick, horizon):
        return self.window[0] <= tick <= self.window[1] and tick + self.ticks <= horizon


def stochastic(program):
    if isinstance(program, OptimizedProgram) and program.source_stochastic:
        return True
    return any(r.risk for group in program.incoming.values() for r in group)


def history_scale(program):
    """Use the same numeric path for seeded sampling after removing unreachable rules."""
    if not program.horizon:
        return 1
    # Program callers may edit a retained weight after compilation.
    scale = program.source_scale if isinstance(program, OptimizedProgram) else 1
    if scale is None or scale.bit_length() * program.horizon > 4096:
        return None
    for group in program.incoming.values():
        for rule in group:
            weights = (rule.weight,)
            if rule.risk:
                p, _ = rule.risk
                weights = (rule.weight * (1 - p), rule.weight * p)
            for weight in weights:
                scale = math.lcm(scale, weight.denominator)
                if scale.bit_length() * program.horizon > 4096:
                    return None
    return scale


class OptimizedProgram(Program):
    """Preserve Program tuple compatibility and source-level query conventions."""

    @classmethod
    def wrap(cls, program, source_stochastic, source_scale):
        result = cls(*program)
        result.source_stochastic = source_stochastic
        result.source_scale = source_scale
        return result

    def _replace(self, **changes):
        return self.wrap(super()._replace(**changes), self.source_stochastic, self.source_scale)
