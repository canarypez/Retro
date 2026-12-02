"""Retro: finite-horizon backward planning with conditioned path sampling."""
import argparse
import math
import random
import sys
import struct
from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path


@dataclass
class Rule:
    name: str
    source: str
    target: str
    weight: float
    costs: dict
    ticks: int = 1
    guards: dict = field(default_factory=dict)
    gains: dict = field(default_factory=dict)
    risk: tuple | None = None
    window: tuple = (0, 100)

    def available(self, tick, horizon):
        return self.window[0] <= tick <= self.window[1] and tick + self.ticks <= horizon


def quantities(tokens, pools):
    values = {}
    for token in tokens:
        key, amount = token.split("=")
        if key not in pools or key in values:
            raise ValueError(f"unknown or repeated resource {key}")
        values[key] = number(amount)
    return values


def number(token, positive=False):
    value = float(token)
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"invalid quantity {token}")
    return value


def parse(source):
    pools, incoming, rules = {}, defaultdict(list), {}
    modifiers, reserves = set(), {}
    start = levels = horizon = None
    for line, raw in enumerate(source.splitlines(), 1):
        tokens = raw.partition("#")[0].split()
        if not tokens:
            continue
        try:
            match tokens:
                case ["start", state] if start is None:
                    start = state
                case ["horizon", n] if horizon is None and 0 <= int(n) <= 100:
                    horizon = int(n)
                case ["resource", key, amount, "half", life] if key not in pools:
                    pools[key] = number(amount), number(life, True)
                case ["want", *goals] if goals and levels is None:
                    levels = goals
                case ["rule", name, src, "->", dst, "weight", w, *payments] if name not in rules:
                    rule = Rule(name, src, dst, number(w, True), quantities(payments, pools))
                    incoming[dst].append(rule)
                    rules[name] = rule
                case ["reserve", goal, *items] if items and levels and goal in levels and goal not in reserves:
                    reserves[goal] = quantities(items, pools)
                case [kind, name, *items] if name in rules and (kind, name) not in modifiers and items:
                    rule = rules[name]
                    if kind == "duration" and len(items) == 1 and 1 <= int(items[0]) <= 100:
                        rule.ticks = int(items[0])
                    elif kind == "require":
                        rule.guards = quantities(items, pools)
                    elif kind == "gain":
                        rule.gains = quantities(items, pools)
                    elif kind == "window" and len(items) == 2:
                        first, last = map(int, items)
                        if not 0 <= first <= last <= 100:
                            raise ValueError("expected inclusive start ticks 0 <= first <= last <= 100")
                        rule.window = first, last
                    elif kind == "risk" and len(items) == 3 and items[1] == "->":
                        try:
                            probability = Fraction(items[0])
                        except ZeroDivisionError as exc:
                            raise ValueError("invalid risk probability") from exc
                        if not 0 < probability < 1 or items[2] == rule.target:
                            raise ValueError("risk needs a distinct outcome and probability strictly between 0 and 1")
                        rule.risk = probability, items[2]
                    else:
                        raise ValueError("invalid rule modifier")
                    modifiers.add((kind, name))
                case _:
                    raise ValueError("invalid or duplicate declaration")
        except ValueError as exc:
            raise ValueError(f"line {line}: {exc}") from exc
    if start is None or levels is None or horizon is None:
        raise ValueError("expected start, want and horizon")
    return pools, incoming, start, levels, horizon, reserves


def balance_after(entry, cost, decay, gain):
    return (entry - cost) * decay + gain


def advance(rule, budget, pools):
    if any(budget[k] < v for table in (rule.guards, rule.costs) for k, v in table.items()):
        return None
    after = {k: balance_after(v, rule.costs.get(k, 0), 0.5 ** (rule.ticks / pools[k][1]),
                              rule.gains.get(k, 0)) for k, v in budget.items()}
    if not all(math.isfinite(v) for v in after.values()):
        raise ValueError(f"resource overflow in {rule.name}")
    return after


def policy(program, *, score_only=False):
    pools, incoming, start, goals, horizon, reserves = program
    outgoing = defaultdict(list)
    for rules in incoming.values():
        for rule in rules:
            outgoing[rule.source].append(rule)
    decisions = {}
    zero = (Fraction(0),) * len(goals)

    @lru_cache(None)
    def value(state, tick, balances):
        budget = dict(zip(pools, balances))
        if tick == horizon:
            accepted = all(budget[k] >= v for k, v in reserves.get(state, {}).items())
            return tuple(Fraction(int(state == g and accepted)) for g in goals)
        best = zero
        choice = None
        for rule in outgoing[state]:
            end = tick + rule.ticks
            if not rule.available(tick, horizon):
                continue
            after = advance(rule, budget, pools)
            if after is None:
                continue
            outcomes = [(1, rule.target)]
            if rule.risk:
                p, alternate = rule.risk
                outcomes = [(1 - p, rule.target), (p, alternate)]
            edges = [(p, (dst, end, tuple(after.values()))) for p, dst in outcomes]
            scores = [(p, value(*node)) for p, node in edges]
            score = tuple(sum(p * vector[i] for p, vector in scores) for i in range(len(goals)))
            if choice is None or score > best or (score == best and rule.name < choice[0]):
                best, choice = score, (rule.name, edges)
        if choice and not score_only:
            decisions[state, tick, balances] = choice
        return best

    root = (start, 0, tuple(v for v, _ in pools.values()))
    score = value(*root)
    if score_only:
        value.cache_clear()
        return score
    lines = ["goal probabilities " + " ".join(f"{g}={p}" for g, p in zip(goals, score))]
    nodes = [root]
    ids = {root: 0}
    for i, node in enumerate(nodes):
        state, tick, balances = node
        label = f"#{i} tick={tick} state={state}"
        for k, v in zip(pools, balances):
            label += f" {k}={v:.8g}"
        if node not in decisions:
            status = "accepted" if any(value(*node)) else "missed"
            lines.append(f"{label} [{status}]")
            continue
        action, edges = decisions[node]
        branches = []
        for p, child in edges:
            if child not in ids:
                ids[child] = len(nodes)
                nodes.append(child)
            branches.append(f"{p} -> #{ids[child]}")
        lines.append(f"{label} take {action} ({', '.join(branches)})")
    return score, lines


def size_resource(program, pool, threshold, limit):
    """Find the least whole-unit top-up meeting the primary goal probability."""
    pools, *rest = program
    if pool not in pools or not 0 < threshold <= 1 or not 0 <= limit <= 2**53:
        raise ValueError("expected a declared pool, probability in (0,1], and unit cap in [0,2^53]")
    initial, life = pools[pool]

    def meets(units):
        amount = initial + units
        changed = dict(pools, **{pool: (amount, life)})
        return policy((changed, *rest), score_only=True)[0] >= threshold

    if meets(0):
        return 0
    if not meets(limit):
        return None
    low, high = 0, limit
    while high - low > 1:
        mid = (low + high) // 2
        if meets(mid):
            high = mid
        else:
            low = mid
    return high


def minimum_entry(rule, key, life, needed):
    """Invert the runtime comparison, including rounding at the boundary."""
    cost = rule.costs.get(key, 0)
    floor = max(0.0, cost, rule.guards.get(key, 0))
    decay = 0.5 ** (rule.ticks / life)
    gain = rule.gains.get(key, 0)
    if needed == math.inf:
        return math.inf
    if balance_after(floor, cost, decay, gain) >= needed:
        return floor
    if balance_after(sys.float_info.max, cost, decay, gain) < needed:
        return math.inf
    # Nonnegative IEEE-754 numbers and their unsigned bit patterns sort alike.
    low = int.from_bytes(struct.pack(">d", floor), "big")
    high = 0x7fefffffffffffff
    while high - low > 1:
        mid = (low + high) // 2
        value = struct.unpack(">d", mid.to_bytes(8, "big"))[0]
        if balance_after(value, cost, decay, gain) >= needed:
            high = mid
        else:
            low = mid
    return struct.unpack(">d", high.to_bytes(8, "big"))[0]


def explain_failure(program, goal):
    pools, incoming, start, _, horizon, reserves = program
    frontier = {}
    matched = False

    def visit(state, ticks, needed, path):
        nonlocal matched
        if ticks:
            for rule in incoming[state]:
                if rule.available(ticks - rule.ticks, horizon):
                    entry = {k: minimum_entry(rule, k, life, needed[k])
                             for k, (_, life) in pools.items()}
                    visit(rule.source, ticks - rule.ticks, entry, (rule,) + path)
            return
        if state != start:
            return
        matched = True
        target = tuple(max(needed[k], initial) for k, (initial, _) in pools.items())
        if any(math.isinf(v) for v in target):
            return
        if any(all(a <= b for a, b in zip(old, target)) for old in frontier):
            return
        # Replay to exclude budgets that overflow, even if they meet a lower bound.
        repaired = dict(zip(pools, target))
        actual = {k: v for k, (v, _) in pools.items()}
        failure = None
        tick = 0
        for rule in path:
            for k, (_, life) in pools.items():
                cost = rule.costs.get(k, 0)
                guard = rule.guards.get(k, 0)
                if failure is None and actual[k] < max(cost, guard):
                    label = "guard" if guard > cost else "cost"
                    failure = f"tick {tick}, {rule.name} {label}: {k}={actual[k]:.8g}, needs {max(cost, guard):.8g}"
                decay = 0.5 ** (rule.ticks / life)
                gain = rule.gains.get(k, 0)
                repaired[k] = balance_after(repaired[k], cost, decay, gain)
                if not math.isfinite(repaired[k]):
                    return
                if failure is None:
                    actual[k] = balance_after(actual[k], cost, decay, gain)
            tick += rule.ticks
        if failure is None:
            for k, amount in reserves.get(goal, {}).items():
                if actual[k] < amount:
                    failure = f"tick {tick}, final reserve: {k}={actual[k]:.8g}, needs {amount:.8g}"
                    break
        for old in list(frontier):
            if all(a <= b for a, b in zip(target, old)):
                del frontier[old]
        frontier[target] = (path, failure)

    visit(goal, horizon, {k: reserves.get(goal, {}).get(k, 0) for k in pools}, ())
    if not matched:
        return [f"{goal}: no path from {start} at exactly {horizon} ticks"]
    if not frontier:
        return [f"{goal}: no finite initial-resource increase can repair an exact-time path"]
    lines = [f"{goal}: minimal initial-resource repairs (one path per alternative)"]
    for target, (path, failure) in frontier.items():
        lines.append("  " + (" -> ".join(r.name for r in path) or "(initial state)"))
        lines.append(f"    blocked at {failure}")
        for (key, (initial, _)), value in zip(pools.items(), target):
            if value > initial:
                lines.append(f"    set {key}={value!r} (increase by {value-initial:.8g})")
    return lines


def solve(program, rng):
    pools, incoming, start, levels, horizon, reserves = program
    if any(rule.risk for rules in incoming.values() for rule in rules):
        raise ValueError("program declares risk; use --policy")

    def candidates(state, remaining):
        if remaining == 0:
            if state == start:
                yield (), {k: v for k, (v, _) in pools.items()}, 0.0
            return
        for rule in incoming[state]:
            if not rule.available(remaining - rule.ticks, horizon):
                continue
            for path, budget, score in candidates(rule.source, remaining - rule.ticks):
                after = advance(rule, budget, pools)
                if after is None:
                    continue
                yield path + (rule.name,), after, score + math.log(rule.weight)

    for rank, goal in enumerate(levels):
        best = -math.inf
        count = 0
        for path, budget, score in candidates(goal, horizon):
            if any(budget[k] < v for k, v in reserves.get(goal, {}).items()):
                continue
            # Gumbel-max samples from the normalized products of rule weights.
            u = rng.random()
            while u == 0:
                u = rng.random()
            draw = score - math.log(-math.log(u))
            count += 1
            if draw > best:
                best, chosen = draw, (path, budget)
        if count:
            return goal, rank, count, *chosen
    return None


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("--seed", type=int)
    cli.add_argument("--explain", action="store_true", help="explain skipped goals and initial-resource repairs")
    cli.add_argument("--policy", action="store_true", help="compute an adaptive policy and exact goal probabilities")
    cli.add_argument("--size", nargs=3, metavar=("POOL", "PROBABILITY", "MAX_UNITS"),
                     help="find a minimum whole-unit top-up for the first goal, then print its policy")
    args = cli.parse_args()
    try:
        program = parse(args.file.read_text(encoding="utf-8-sig"))
        if args.policy or args.size:
            if args.explain or args.seed is not None:
                cli.error("--policy is a separate analysis; omit --seed and --explain")
            if args.size:
                pool, target, cap = args.size
                units = size_resource(program, pool, Fraction(target), int(cap))
                if units is None:
                    sys.exit(f"target {target} unreachable within {cap} extra units of {pool}")
                initial, life = program[0][pool]
                program[0][pool] = initial + units, life
                print(f"minimum_extra={units} {pool}={initial + units!r} target={target}")
            probabilities, lines = policy(program)
            print("\n".join(lines))
            sys.exit(0 if any(probabilities) else 1)
        result = solve(program, random.Random(args.seed))
        if args.explain:
            skipped = program[3] if result is None else program[3][:result[1]]
            for goal in skipped:
                for detail in explain_failure(program, goal):
                    print(detail, flush=True)
    except (OSError, ValueError, ZeroDivisionError) as exc:
        cli.exit(2, f"{exc}\n")
    if result is None:
        sys.exit("unreachable: all goal levels exhausted")
    goal, rank, count, path, budget = result
    print(f"goal={goal} degradation={rank} feasible_paths={count}")
    print(" -> ".join(path) or "(initial state)")
    print(" ".join(f"{k}={v:.5g}" for k, v in budget.items()))
