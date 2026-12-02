"""Retro: finite-horizon backward planning with conditioned path sampling."""
import argparse
import difflib
import json
import math
import random
import sys
import struct
import time
from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

__version__ = "0.3.0"


class SearchLimit(RuntimeError):
    pass


class Budget:
    @classmethod
    def for_horizon(cls, horizon, maximum=None, timeout=8):
        default = 25000 << min(3, max(0, horizon - 8))
        return cls(default if maximum is None else maximum, timeout)

    def __init__(self, max_states=25000, timeout=8):
        if max_states < 1 or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("search limits must be positive and finite")
        self.max_states = max_states
        self.deadline = time.monotonic() + timeout
        self.states = 0

    def check(self):
        if time.monotonic() >= self.deadline:
            raise SearchLimit("search timeout; increase --timeout or shorten the horizon")

    def state(self):
        self.check()
        if self.states >= self.max_states:
            raise SearchLimit(f"evaluated {self.states} states; at least {self.states+1} required "
                              f"(--max-states {self.max_states}); total unknown")
        self.states += 1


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
        if token.count("=") != 1 or not all(token.split("=")):
            raise ValueError(f"expected POOL=AMOUNT, got {token!r}")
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


def load_program(path):
    def rows(file, ancestors):
        file = file.resolve()
        if file in ancestors:
            raise ValueError(f"include cycle: {' -> '.join(str(p) for p in (*ancestors, file))}")
        if len(ancestors) >= 100:
            raise ValueError("include nesting exceeds 100")
        for line, raw in enumerate(file.read_text(encoding="utf-8-sig").splitlines(), 1):
            words = raw.partition("#")[0].split()
            if words[:1] == ["include"]:
                if len(words) != 2:
                    raise ValueError(f"{file}:{line}: expected include PATH")
                yield from rows(file.parent / words[1], (*ancestors, file))
            else:
                yield f"{file}:{line}", raw
    return parse_rows(rows(Path(path), ()))


def parse(source):
    return parse_rows(enumerate(source.splitlines(), 1))


def parse_rows(rows):
    pools, incoming, rules = {}, defaultdict(list), {}
    reserves = {}
    start = levels = horizon = None
    stages = [[], [], []]
    keywords = "start horizon resource want rule wait reserve duration require gain window risk".split()
    seen = {}
    for line, raw in rows:
        tokens = raw.partition("#")[0].split()
        if not tokens:
            continue
        kind = tokens[0]
        if kind not in keywords:
            near = difflib.get_close_matches(kind, keywords, n=1)
            hint = f"; did you mean {near[0]!r}?" if near else ""
            raise ValueError(f"line {line}: unknown declaration {kind!r}{hint}")
        if kind == "wait" and len(tokens) == 3:
            _, name, state = tokens
            tokens = ["rule", name, state, "->", state, "weight", "1"]
            kind = "rule"
        if len(tokens) < 2:
            raise ValueError(f"line {line}: missing arguments for {kind}")
        if kind == "horizon" and (len(tokens) != 2 or not tokens[1].isascii()
                                  or not tokens[1].isdigit() or not 0 <= int(tokens[1]) <= 100):
            raise ValueError(f"line {line}: horizon must be an integer in 0..100")
        identity = (kind,) if kind in ("start", "want", "horizon") else (kind, tokens[1])
        if identity in seen:
            raise ValueError(f"line {line}: duplicate {' '.join(identity)}; first declared at line {seen[identity]}")
        seen[identity] = line
        stage = 0 if kind in ("resource", "want", "start", "horizon") else 1 if kind == "rule" else 2
        stages[stage].append((line, tokens))
    for line, tokens in (row for stage in stages for row in stage):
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
                case [kind, name, *items] if kind in ("duration", "require", "gain", "window", "risk") and name in rules and items:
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
                case _:
                    kind = tokens[0]
                    if kind == "horizon":
                        raise ValueError("horizon must be an integer in 0..100")
                    if kind in ("window", "duration", "require", "gain", "risk") and tokens[1] not in rules:
                        raise ValueError(f"unknown action {tokens[1]!r}")
                    raise ValueError(f"invalid {kind} declaration: {' '.join(tokens)}")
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
        return None
    return after


def policy(program, *, score_only=False, limits=None, nodes_out=None):
    limits = limits or Budget.for_horizon(program[4])
    limits.states = 0
    pools, incoming, start, goals, horizon, reserves = program
    outgoing = defaultdict(list)
    for rules in incoming.values():
        for rule in rules:
            outgoing[rule.source].append(rule)
    decisions = {}
    zero = (Fraction(0),) * len(goals)

    @lru_cache(maxsize=limits.max_states)
    def value(state, tick, balances):
        limits.state()
        budget = dict(zip(pools, balances))
        if tick == horizon:
            accepted = all(budget[k] >= v for k, v in reserves.get(state, {}).items())
            return tuple(Fraction(int(state == g and accepted)) for g in goals)
        best = zero
        choice = None
        for rule in outgoing[state]:
            limits.check()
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
        limits.check()
        state, tick, balances = node
        label = f"#{i} tick={tick} state={state}"
        for k, v in zip(pools, balances):
            label += f" {k}={v:.8g}"
        if node not in decisions:
            status = "accepted" if any(value(*node)) else "missed"
            if nodes_out is not None:
                nodes_out.append(dict(id=i, state=state, tick=tick, balances=dict(zip(pools, balances)), status=status))
            lines.append(f"{label} [{status}]")
            continue
        action, edges = decisions[node]
        branches = []
        transitions = []
        for p, child in edges:
            if child not in ids:
                ids[child] = len(nodes)
                nodes.append(child)
            branches.append(f"{p} -> #{ids[child]}")
            transitions.append(dict(probability=str(p), node=ids[child]))
        if nodes_out is not None:
            nodes_out.append(dict(id=i, state=state, tick=tick, balances=dict(zip(pools, balances)),
                                  action=action, outcomes=transitions))
        lines.append(f"{label} take {action} ({', '.join(branches)})")
    value.cache_clear()
    return score, lines


def size_resource(program, pool, threshold, limit, limits=None):
    """Find the least whole-unit top-up meeting the primary goal probability."""
    pools, *rest = program
    limits = limits or Budget.for_horizon(program[4])
    if pool not in pools:
        raise ValueError(f"unknown resource {pool!r}")
    if not 0 < threshold <= 1 or not 0 <= limit <= 2**53:
        raise ValueError("expected a declared pool, probability in (0,1], and unit cap in [0,2^53]")
    initial, life = pools[pool]

    def meets(units):
        amount = initial + units
        changed = dict(pools, **{pool: (amount, life)})
        return policy((changed, *rest), score_only=True, limits=limits)[0] >= threshold

    if meets(0):
        return 0
    # Overflow makes an action unavailable. Certify monotonicity on the
    # searched interval by bounding this pool across every possible history.
    upper = initial + limit
    _, incoming, _, _, horizon, _ = program
    largest_gain = max((r.gains.get(pool, 0) for group in incoming.values() for r in group), default=0)
    for _ in range(horizon):
        upper = max(upper, upper * 0.5 ** (1 / life) + largest_gain)
    if not math.isfinite(upper):
        raise ValueError("cannot certify monotone sizing: possible overflow in the selected pool")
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


def explain_failure(program, goal, limits=None):
    limits = limits or Budget()
    pools, incoming, start, _, horizon, reserves = program
    frontier = {}
    matched = False

    def visit(state, ticks, needed, path):
        nonlocal matched
        limits.check()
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


def solve(program, rng, limits=None, *, best=False, details=None, report_discarded=False):
    limits = limits or Budget()
    pools, incoming, start, levels, horizon, reserves = program
    edges = defaultdict(list)
    for group in incoming.values():
        for rule in group:
            weight = Fraction(rule.weight)
            if rule.risk is None:
                edges[rule.target].append((rule, rule.name, weight))
                continue
            probability, alternate = rule.risk
            for p, destination in ((1 - probability, rule.target), (probability, alternate)):
                edges[destination].append((rule, f"{rule.name}[{destination}]", weight * p))

    def candidates(state, remaining):
        limits.check()
        if remaining == 0:
            if state == start:
                yield (), {k: v for k, (v, _) in pools.items()}, Fraction(1)
            return
        for rule, label, mass in edges[state]:
            if not rule.available(remaining - rule.ticks, horizon):
                continue
            for path, budget, score in candidates(rule.source, remaining - rule.ticks):
                after = advance(rule, budget, pools)
                if after is None:
                    continue
                yield path + (label,), after, score * mass

    for rank, goal in enumerate(levels):
        highest = -math.inf
        total = Fraction(0)
        count = 0
        for path, budget, score in candidates(goal, horizon):
            if any(budget[k] < v for k, v in reserves.get(goal, {}).items()):
                continue
            # Gumbel-max samples from the normalized products of rule weights.
            total += score
            draw = score
            if not best:
                u = rng.random()
                while u == 0:
                    u = rng.random()
                draw = math.log(score.numerator) - math.log(score.denominator) - math.log(-math.log(u))
            count += 1
            if draw > highest:
                highest, chosen, chosen_mass = draw, (path, budget), score
        if count:
            if details is not None:
                details.update(mass=chosen_mass, feasible_mass=total, conditional_probability=chosen_mass / total)
                if report_discarded:
                    complete = sum(m for state in set(edges) | {start}
                                   for _, _, m in candidates(state, horizon))
                    details["discarded_complete_mass"] = complete - total
            return goal, rank, count, *chosen
    return None


class Unreachable(Exception):
    pass


def rational_text(value):
    try:
        return str(value)
    except ValueError:
        # Python limits decimal conversions for very large integers.
        return f"{hex(value.numerator)}/{hex(value.denominator)}"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    cli.add_argument("--seed", type=int)
    cli.add_argument("--explain", action="store_true", help="explain skipped goals and initial-resource repairs")
    cli.add_argument("--policy", action="store_true", help="compute an adaptive policy and exact goal probabilities")
    cli.add_argument("--best", action="store_true", help="select the highest-mass feasible history")
    cli.add_argument("--mass-report", action="store_true", help="also enumerate discarded complete histories")
    cli.add_argument("--json", action="store_true", help="emit one machine-readable result")
    cli.add_argument("--version", action="version", version=__version__)
    cli.add_argument("--max-states", type=int, help="state budget per policy solve (adaptive default)")
    cli.add_argument("--timeout", type=float, default=8, help="search deadline in seconds (default 8)")
    cli.add_argument("--size", nargs=3, metavar=("POOL", "PROBABILITY", "MAX_UNITS"),
                     help="find a minimum whole-unit top-up for the first goal, then print its policy")
    args = cli.parse_args()
    lines, document = [], {}
    code = 0
    try:
        program = load_program(args.file)
        pools, incoming, _, goals, horizon, _ = program
        limits = Budget.for_horizon(horizon, args.max_states, args.timeout)
        stochastic = any(r.risk for group in incoming.values() for r in group)
        control = args.policy or args.size or (args.explain and stochastic and not args.best)
        if control:
            if args.best or args.mass_report or args.seed is not None:
                raise ValueError("policy queries do not take --best, --mass-report or --seed")
            if args.size:
                pool, target, cap = args.size
                units = size_resource(program, pool, Fraction(target), int(cap), limits)
                if units is None:
                    raise Unreachable(f"target {target} unreachable within {cap} extra units of {pool}")
                initial, life = pools[pool]
                if args.explain and units:
                    previous = dict(pools, **{pool: (initial + units - 1, life)})
                    below = policy((previous, *program[1:]), score_only=True, limits=limits)[0]
                    document["probability_one_unit_below"] = str(below)
                    lines.append(f"one fewer extra unit: {goals[0]} probability={below}")
                pools[pool] = initial + units, life
                document.update(minimum_extra=units, resource=pool, initial_balance=initial+units, target=target)
                lines.append(f"minimum_extra={units} {pool}={initial + units!r} target={target}")
            nodes = []
            probabilities, graph = policy(program, limits=limits, nodes_out=nodes if args.json or args.explain else None)
            document.update(query="policy", probabilities=dict(zip(goals, map(str, probabilities))), nodes=nodes)
            lines.extend(graph)
            if args.explain:
                # Propagate occupancy through the selected finite-horizon policy.
                arrivals = defaultdict(Fraction, {0: Fraction(1)})
                reasons = defaultdict(Fraction)
                blocked = []
                by_source = defaultdict(list)
                for group in incoming.values():
                    for rule in group:
                        by_source[rule.source].append(rule)
                for node in sorted(nodes, key=lambda n: n["tick"]):
                    limits.check()
                    probability = arrivals[node["id"]]
                    for rule in by_source[node["state"]]:
                        if not rule.available(node["tick"], horizon):
                            continue
                        for pool, balance in node["balances"].items():
                            needed = max(rule.costs.get(pool, 0), rule.guards.get(pool, 0))
                            if balance < needed:
                                blocked.append(dict(node=node["id"], action=rule.name, resource=pool,
                                                    available=balance, required=needed))
                    for edge in node.get("outcomes", ()):
                        arrivals[edge["node"]] += probability * Fraction(edge["probability"])
                    if "status" in node and (node["state"] != goals[0] or node["status"] != "accepted"):
                        reason = ("no legal action" if node["tick"] < horizon else
                                  "terminal reserve missed" if node["state"] == goals[0] else "other terminal state")
                        key = f"tick {node['tick']}, state {node['state']}: {reason}"
                        reasons[key] += probability
                document["primary_misses"] = {key: str(v) for key, v in reasons.items()}
                document["blocked_alternatives"] = blocked
                lines.extend(f"primary miss {key}, probability={v}" for key, v in reasons.items())
                lines.extend("node #{node}: {action} needs {resource}={required:g}, available={available:.8g}"
                             .format(**item) for item in blocked)
            code = int(not any(probabilities))
        else:
            if args.best and args.seed is not None:
                raise ValueError("--best does not take --seed")
            if args.best and stochastic and args.explain:
                raise ValueError("use --explain alone for a stochastic policy explanation")
            details = {}
            result = solve(program, random.Random(args.seed), limits, best=args.best,
                           details=details, report_discarded=args.mass_report)
            if args.explain:
                for goal in goals if result is None else goals[:result[1]]:
                    lines.extend(explain_failure(program, goal, limits))
                document["explanation"] = list(lines)
            if result is None:
                raise Unreachable("unreachable: all goal levels exhausted")
            goal, rank, count, path, budget = result
            document.update(query="best" if args.best else "sample", goal=goal, degradation=rank,
                            feasible_paths=count, path=path, balances=budget)
            document.update({k: rational_text(v) for k,v in details.items()})
            lines.extend([f"goal={goal} degradation={rank} feasible_paths={count}",
                          " -> ".join(path) or "(initial state)",
                          " ".join(f"{k}={v:.5g}" for k,v in budget.items()),
                          " ".join(f"{k}={document[k]}" for k in details)])
    except (SearchLimit, Unreachable, OSError, ValueError, ZeroDivisionError) as exc:
        code = 3 if isinstance(exc, SearchLimit) else 1 if isinstance(exc, Unreachable) else 2
        if code != 1:
            lines, document = [], {}
        document["error"] = str(exc)
        if not args.json:
            if lines:
                print("\n".join(lines), flush=True)
            cli.exit(code, f"{exc}\n")
    if args.json:
        print(json.dumps(dict(document, exit_code=code), ensure_ascii=True))
    else:
        print("\n".join(lines))
    cli.exit(code)


if __name__ == "__main__":
    main()
