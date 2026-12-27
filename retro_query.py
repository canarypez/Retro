"""Compile a Retro primary-goal frontier once and query many budgets and targets."""
import argparse
import json
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction

import retro
from retro_proof import model_info
from retro_std import ir
from retro_std.cache import cache_key, read_entry, write_entry


@dataclass(frozen=True)
class Frontier:
    goal: str
    resources: tuple
    points: tuple
    projections: tuple
    work_units: int
    cache_hit: bool | None = None

    def bounds(self, balances):
        """Return achievable and optimistic probabilities at a complete budget."""
        if set(balances) != set(self.resources):
            raise ValueError("supply exactly one balance per declared resource")
        coords = tuple(retro.number(str(balances[k])) for k in self.resources)
        if len(coords) == 1:
            # Scalar curves strictly increase in both threshold and probability.
            i = bisect_right(self.points, coords, key=lambda row: row[0])
            p = self.points[i-1][1]
            return p, p
        lower = self.points[0][1]
        for need, p in self.points:
            if need[0] > coords[0]:
                break
            if p > lower and all(a <= b for a, b in zip(need, coords)):
                lower = p
        upper = lower
        if self.projections:
            upper = min(curve[bisect_right(curve, x, key=lambda row: row[0])-1][1]
                        for x, curve in zip(coords, self.projections))
        return lower, upper

    def requirements(self, probability):
        """Return the incomparable budgets that attain the requested probability."""
        goal = Fraction(probability)
        if not 0 <= goal <= 1:
            raise ValueError("target must be between zero and one")
        if len(self.resources) == 1:
            i = bisect_left(self.points, goal, key=lambda row: row[1])
            return [] if i == len(self.points) else [{self.resources[0]: self.points[i][0][0]}]
        eligible = [coords for coords, p in self.points if p >= goal]
        return [dict(zip(self.resources, coords)) for coords in retro.minimal_budgets(eligible)]


def _frontier_key(program, epsilon):
    # The same surface answers every initial budget. Keep pool order and
    # half-lives, including the rounded decay factors used on this platform.
    pools = {k: (0., life) for k, (_, life) in program.pools.items()}
    digest = model_info(program._replace(pools=pools))[1]
    return cache_key("frontier", dict(model=digest, optimized=isinstance(program, retro.OptimizedProgram),
                                      decay=[retro.decay_step(life).hex() for _, life in pools.values()],
                                      epsilon=float(epsilon).hex() if epsilon else None))


def _encode(index):
    def row(coords, p):
        return [*(ir._encode_number(x) for x in coords), retro.rational_text(p)]

    return dict(goal=index.goal, resources=list(index.resources),
                points=[row(c, p) for c, p in index.points],
                projections=[[row((x,), p) for x, p in curve] for curve in index.projections])


def _decode_rows(rows, width):
    """Require sorted, finite thresholds with a baseline at the origin."""
    if not isinstance(rows, list) or not rows:
        raise ValueError("missing frontier rows")
    result = []
    for row in rows:
        if not isinstance(row, list) or len(row) != width + 1:
            raise ValueError("invalid frontier row")
        coords = tuple(ir._number(x) for x in row[:-1])
        p = ir._fraction(row[-1])
        if not 0 <= p <= 1 or retro.rational_text(p) != row[-1]:
            raise ValueError("invalid frontier probability")
        if not result:
            if any(coords):
                raise ValueError("missing zero-budget baseline")
        elif coords <= result[-1][0] or p <= (result[-1][1] if width == 1 else result[0][1]):
            raise ValueError("invalid frontier order or dominated point")
        result.append((coords, p))
    return tuple(result)


def _restore(payload, goal, keys, epsilon):
    if (payload.keys() != {"goal", "resources", "points", "projections"}
            or payload["goal"] != goal or payload["resources"] != list(keys)
            or not isinstance(payload["projections"], list)
            or len(payload["projections"]) != (len(keys) if epsilon else 0)):
        raise ValueError("invalid cached frontier")
    points = _decode_rows(payload["points"], len(keys))
    projections = tuple(tuple((coords[0], p) for coords, p in _decode_rows(rows, 1))
                        for rows in payload["projections"])
    for axis, curve in enumerate(projections):
        for coords, p in points:
            if p > curve[bisect_right(curve, coords[axis], key=lambda row: row[0])-1][1]:
                raise ValueError("frontier exceeds projected upper bound")
    return Frontier(goal, keys, points, projections, 0, cache_hit=True)


def compile_frontier(program, *, epsilon=0., limits=None, cache_dir=None):
    """Build a reusable primary-goal frontier, optionally caching it across processes.

    A positive epsilon enables certified budget bounds. On a cache hit no
    solver work is charged. The deadline still applies to loading the index.
    """
    limits = limits or retro.Budget.for_horizon(program.horizon)
    keys = tuple(program.pools)
    if len(keys) not in (1, 2, 3):
        raise ValueError("budget queries require one to three resource pools")
    if not 0 <= epsilon < 1 or (epsilon and len(keys) == 1):
        raise ValueError("epsilon must be in [0, 1) and requires multiple pools when positive")
    if cache_dir is not None:
        limits.states = 0
        limits.check()
        cache_id = _frontier_key(program, epsilon)
        payload = read_entry(cache_dir, "frontier", cache_id)
        if payload is not None:
            try:
                index = _restore(payload, program.levels[0], keys, epsilon)
            except (ValueError, OverflowError, ZeroDivisionError):
                pass  # Malformed cache entries are rebuilt from the model.
            else:
                limits.check()
                return index
        limits.check()
    projections = []
    if len(keys) == 1:
        curve, _ = retro.primary_frontier(program, limits)
        points = tuple(((x,), p) for x,p in curve)
    else:
        primary = program._replace(levels=program.levels[:1])
        tables = retro.pareto_tables(primary, limits, epsilon=epsilon)
        points = tuple((point[:-1], point[-1][0]) for point in tables[0, program.start])
        del tables
    work = limits.states
    if epsilon:
        for key in keys:
            # Removing the other resource constraints relaxes the original problem.
            sub = program._replace(pools={key: program.pools[key]})
            curve, _ = retro.primary_frontier(sub, limits)
            projections.append(tuple(curve))
            work += limits.states
    index = Frontier(program.levels[0], keys, points, tuple(projections), work,
                     cache_hit=False if cache_dir is not None else None)
    if cache_dir is not None:
        payload = _encode(index)
        limits.check()
        write_entry(cache_dir, "frontier", cache_id, payload)
    return index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    parser.add_argument("--budget", nargs="+", action="append", default=[], metavar="POOL=AMOUNT")
    parser.add_argument("--target", action="append", default=[], metavar="PROBABILITY")
    parser.add_argument("--pareto-epsilon", type=float, default=0.)
    parser.add_argument("--cache-dir", help="reuse a primary-goal frontier across invocations")
    parser.add_argument("--max-states", type=int)
    parser.add_argument("--timeout", type=float, default=8)
    args = parser.parse_args()
    if not args.budget and not args.target:
        parser.error("provide --budget or --target")
    try:
        program = retro.load_program(args.file)
        limits = retro.Budget.for_horizon(program.horizon, args.max_states, args.timeout)
        index = compile_frontier(program, epsilon=args.pareto_epsilon, limits=limits,
                                 cache_dir=args.cache_dir)
        budgets = []
        for tokens in args.budget:
            balance = retro.quantities(tokens, program.pools)
            lower, upper = index.bounds(balance)
            budgets.append(dict(balances=balance, lower=retro.rational_text(lower),
                                upper=retro.rational_text(upper), certified_optimal=lower == upper))
        targets = []
        for text in args.target:
            p = Fraction(text)
            targets.append(dict(probability=retro.rational_text(p), budgets=index.requirements(p)))
        result = dict(schema=1, semantics=retro.SEMANTICS, goal=index.goal,
                      exact_frontier=not bool(args.pareto_epsilon), budgets=budgets, targets=targets)
        if index.cache_hit is not None:
            result["cache"] = dict(hit=index.cache_hit, work_units=index.work_units)
        print(json.dumps(result))
    except retro.SearchLimit as exc:
        parser.exit(3, f"{exc}\n")
    except (OSError, ValueError, ZeroDivisionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
