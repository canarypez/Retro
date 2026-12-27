"""Retro: finite-horizon backward planning with conditioned path sampling."""
import argparse
import difflib
import json
import math
import random
import sys
import struct
import time
from bisect import bisect_right
from collections import defaultdict
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple
from retro_std.language import Library, Values, external
from retro_std.model import OptimizedProgram, Program, Rule, history_scale, stochastic as is_stochastic

__version__ = "1.9.0"
SEMANTICS = "retro-2026-12-11"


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


class QueryResult(NamedTuple):
    goal: str
    rank: int
    count: int
    path: tuple
    balances: dict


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


def weight_amount(token):
    try:
        value = Fraction(token)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid weight {token!r}; expected a positive rational") from exc
    if value <= 0:
        raise ValueError(f"invalid weight {token!r}; expected a positive rational")
    return value


def number(token, positive=False):
    try:
        value = float(Fraction(token)) if "/" in token else float(token)
    except (ValueError, OverflowError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid quantity {token}") from exc
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"invalid quantity {token}")
    return value


def load_program(path, *, values_only=False, conversions=None, diagnostics=None, type_info=None, fold=False):
    """Load source or a self-contained compiled plan. Supply a dict to request static types."""
    path = Path(path)
    if path.suffix.lower() == ".rir":
        if values_only:
            raise ValueError("compiled plans contain no expression outputs")
        from retro_std.ir import loads
        return loads(path.read_text(encoding="utf-8-sig"),
                     conversions=conversions, diagnostics=diagnostics)

    return parse_rows(source_rows(path), values_only=values_only, conversions=conversions,
                      diagnostics=diagnostics, type_info=type_info, fold=fold)


def source_rows(path, *, dependencies=None):
    """Expand source includes once, preserving diagnostics and optional dependency names."""
    imported = set()

    def rows(file, ancestors):
        file = file.resolve()
        if file in ancestors:
            raise ValueError(f"include cycle: {' -> '.join(str(p) for p in (*ancestors, file))}")
        if len(ancestors) >= 100:
            raise ValueError("include nesting exceeds 100")
        if dependencies is not None:
            dependencies.add(str(file))
        for line, raw in enumerate(file.read_text(encoding="utf-8-sig").splitlines(), 1):
            words = raw.partition("#")[0].split()
            if words[:1] == ["include"]:
                if len(words) != 2:
                    raise ValueError(f"{file}:{line}: expected include PATH")
                if words[1].startswith("std:"):
                    if words[1] not in ("std:core", "std:algorithms", "std:interval", "std:planning"):
                        raise ValueError(f"{file}:{line}: unknown standard module {words[1]!r}")
                    if words[1] in imported:
                        continue
                    imported.add(words[1])
                    if dependencies is not None:
                        dependencies.add(words[1])
                    from importlib.resources import files
                    filename = words[1][4:] + ".retro"
                    for n, source in enumerate(files("retro_std").joinpath(filename).read_text(
                            encoding="utf-8-sig").splitlines(), 1):
                        yield f"{words[1]}:{n}", source
                else:
                    yield from rows(file.parent / words[1], (*ancestors, file))
            else:
                yield f"{file}:{line}", raw
    yield from rows(Path(path), ())


def parse(source, *, type_info=None):
    rows = ((f"<string>:{i}", raw) for i, raw in enumerate(source.splitlines(), 1))
    return parse_rows(rows, type_info=type_info)


def parse_rows(rows, *, values_only=False, conversions=None, diagnostics=None, type_info=None, fold=False):
    if fold and type_info is None:
        type_info = {}
    library = Library()
    if conversions is not None:
        library.conversions = conversions
    from retro_std.components import expand, apply_contracts
    rows, contracts = expand(rows, type_info=type_info)
    library.collect(rows)
    if type_info is not None or library.signatures:
        from retro_std.typecheck import check
        inferred = check(library)
        if type_info is not None:
            signatures = {name: {"arguments": list(args), "result": result}
                          for name, (_, args, result) in library.signatures.items()}
            type_info.update(values=inferred, signatures=signatures)
    if fold:
        folded = library.fold_constants()
        if type_info is not None:
            type_info["folded_expressions"] = folded
    values = library.resolve()
    if diagnostics is not None and library.legacy_atom:
        diagnostics.append('Legacy bare text atom: quote strings and enable names strict for new code.')
    declarations = library.defs or library.functions or library.records or library.emitted
    if values_only or (not library.planning and (declarations or (type_info and type_info.get("components")))):
        return values
    if any(raw.split()[0] in ("worklist", "attempt") for _, raw in library.planning):
        from retro_std.worklist import compile_worklist
        program = compile_worklist(library, parse_planning)
        return apply_contracts(program, contracts, library, quantities, minimum_entry)
    program = parse_planning((loc, library.substitute(loc, raw) if "$" in raw else raw)
                          for loc, raw in library.planning)
    return apply_contracts(program, contracts, library, quantities, minimum_entry)


def parse_planning(rows):
    pools, incoming, rules = {}, defaultdict(list), {}
    reserves = {}
    start = levels = horizon = None
    by = False
    stages = [[], [], []]
    keywords = "start horizon resource want rule wait reserve duration require gain window risk bind".split()
    seen = {}
    for line, raw in rows:
        tokens = raw.partition("#")[0].split()
        if not tokens:
            continue
        kind = tokens[0]
        if kind not in keywords:
            near = difflib.get_close_matches(kind, keywords, n=1)
            hint = f"; did you mean {near[0]!r}?" if near else ""
            raise ValueError(f"{line}: unknown declaration {kind!r}{hint}")
        if kind == "wait" and len(tokens) == 3:
            _, name, state = tokens
            tokens = ["rule", name, state, "->", state, "weight", "1"]
            kind = "rule"
        if len(tokens) < 2:
            raise ValueError(f"{line}: missing arguments for {kind}")
        if kind == "horizon" and (len(tokens) not in (2, 3) or (len(tokens) == 3 and tokens[2] not in ("by", "exactly")) or not tokens[1].isascii()
                                  or not tokens[1].isdigit() or not 0 <= int(tokens[1]) <= 1000):
            raise ValueError(f"{line}: expected integer horizon 0..1000 followed optionally by exactly or by")
        identity = (kind,) if kind in ("start", "want", "horizon") else (kind, tokens[1])
        if identity in seen:
            raise ValueError(f"{line}: duplicate {' '.join(identity)}; first declared at {seen[identity]}")
        seen[identity] = line
        stage = 0 if kind in ("resource", "want", "start", "horizon") else 1 if kind == "rule" else 2
        stages[stage].append((line, tokens))
    for line, tokens in (row for stage in stages for row in stage):
        try:
            match tokens:
                case ["start", state] if start is None:
                    start = state
                case ["horizon", n, *mode] if horizon is None:
                    by = mode == ["by"]
                    horizon = int(n)
                case ["resource", key, amount, "half", life] if key not in pools:
                    pools[key] = number(amount), number(life, True)
                case ["want", *goals] if goals and levels is None:
                    levels = goals
                case ["rule", name, src, "->", dst, "weight", w, *payments] if name not in rules:
                    rule = Rule(name, src, dst, weight_amount(w), quantities(payments, pools))
                    incoming[dst].append(rule)
                    rules[name] = rule
                case ["bind", name, handler] if name in rules:
                    if not handler.isidentifier():
                        raise ValueError("expected a handler identifier")
                    rules[name].handler = handler
                case ["reserve", goal, *items] if items and levels and goal in levels and goal not in reserves:
                    reserves[goal] = quantities(items, pools)
                case [kind, name, *items] if kind in ("duration", "require", "gain", "window", "risk") and name in rules and items:
                    rule = rules[name]
                    if kind == "duration" and len(items) == 1 and 1 <= int(items[0]) <= 1000:
                        rule.ticks = int(items[0])
                    elif kind == "require":
                        rule.guards = quantities(items, pools)
                    elif kind == "gain":
                        rule.gains = quantities(items, pools)
                    elif kind == "window" and len(items) == 2:
                        first, last = map(int, items)
                        if not 0 <= first <= last <= 1000:
                            raise ValueError("expected inclusive start ticks 0 <= first <= last <= 1000")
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
                    if kind in ("window", "duration", "require", "gain", "risk", "bind") and tokens[1] not in rules:
                        raise ValueError(f"unknown action {tokens[1]!r}")
                    raise ValueError(f"invalid {kind} declaration: {' '.join(tokens)}")
        except ValueError as exc:
            raise ValueError(f"{line}: {exc}") from exc
    if start is None or levels is None or horizon is None:
        raise ValueError("expected start, want and horizon")
    return Program(pools, incoming, start, levels, horizon, reserves, by)


@lru_cache(maxsize=512)
def decay_step(life):
    return 0.5 ** (1 / life)


def balance_after(entry, cost, decay, gain, ticks=1):
    value = entry - cost
    for _ in range(ticks):
        value *= decay
    return value + gain


def advance(rule, budget, pools):
    if any(budget[k] < v for table in (rule.guards, rule.costs) for k, v in table.items()):
        return None
    after = {k: balance_after(v, rule.costs.get(k, 0), decay_step(pools[k][1]),
                              rule.gains.get(k, 0), rule.ticks) for k, v in budget.items()}
    if not all(math.isfinite(v) for v in after.values()):
        return None
    return after


def monotone_model(program):
    """Check the finite upper endpoint in every pool before threshold inversion."""
    return all(math.isfinite(balance_after(sys.float_info.max, rule.costs.get(k, 0),
                                           decay_step(life), rule.gains.get(k, 0), rule.ticks))
               for rules in program.incoming.values() for rule in rules
               for k, (_, life) in program.pools.items())


def prune_frontier(candidates, limits, epsilon, stats):
    # Sweep increasing x. A prefix maximum over y tests exact dominance.
    ys = sorted({y for x, y in candidates})
    rank = {y: i for i, y in enumerate(ys, 1)}
    tree = [None] * (len(ys) + 1)
    points = []
    last = {}
    for (x, y), score in sorted(candidates.items()):
        limits.check()
        i = rank[y]
        while i and (tree[i] is None or tree[i] < score):
            i -= i & -i
        if i:
            continue
        if epsilon and score in last:
            a, b = last[score]
            if math.isclose(a, x, rel_tol=epsilon) and math.isclose(b, y, rel_tol=epsilon):
                # Keep the earlier feasible witness with its original coordinates.
                if stats is not None:
                    stats["pruned_points"] += 1
                continue
        points.append((x, y, score))
        last[score] = (x, y)
        i = rank[y]
        while i < len(tree):
            if tree[i] is None or tree[i] < score:
                tree[i] = score
            i += i & -i
    return points


def prune_three_pool(candidates, limits, epsilon, stats):
    """Sweep x; a sparse 2-D Fenwick tree stores prefix maxima over y and z."""
    ys = sorted({y for x, y, z in candidates})
    zs = sorted({z for x, y, z in candidates})
    y_rank = {v: i for i, v in enumerate(ys, 1)}
    z_rank = {v: i for i, v in enumerate(zs, 1)}
    tree = {}
    points = []
    last = {}
    for coords, score in sorted(candidates.items()):
        limits.check()
        x, y, z = coords
        i = y_rank[y]
        dominated = False
        while i and not dominated:
            j = z_rank[z]
            while j:
                previous = tree.get((i, j))
                if previous is not None and previous >= score:
                    dominated = True
                    break
                j -= j & -j
            i -= i & -i
        if dominated:
            continue
        if epsilon and score in last and all(math.isclose(a, b, rel_tol=epsilon)
                                               for a, b in zip(coords, last[score])):
            if stats is not None:
                stats["pruned_points"] += 1
            continue
        points.append((*coords, score))
        last[score] = coords
        i = y_rank[y]
        while i <= len(ys):
            j = z_rank[z]
            while j <= len(zs):
                previous = tree.get((i, j))
                if previous is None or score > previous:
                    tree[i, j] = score
                j += j & -j
            i += i & -i
    return points


def _frontier_rows(program, layers, table, limits):
    """Compute a curve once per reachable score class and tick, retaining every index."""
    aliases = None
    if isinstance(program, OptimizedProgram):
        from retro_std.sharing import analyze
        aliases, _ = analyze(program)
    for tick in range(program.horizon, -1, -1):
        seen = {}
        for state in sorted(layers[tick]):
            if aliases is not None:
                key = aliases[state]
                if key in seen:
                    limits.check()
                    table[tick, state] = table[tick, seen[key]]
                    continue
                seen[key] = state
            yield tick, state


def pareto_tables(program, limits, *, epsilon=0., stats=None, start_at=None):
    """Each point guarantees a lexicographic score above its entry balances."""
    from itertools import product
    if len(program.pools) not in (2, 3) or not monotone_model(program):
        raise ValueError("Pareto DP requires two or three pools with finite monotone transitions")
    if not 0 <= epsilon < 1:
        raise ValueError("relative Pareto tolerance must be in [0, 1)")
    if stats is not None:
        stats["pruned_points"] = 0
    keys = tuple(program.pools)
    zero = (Fraction(0),) * len(program.levels)
    empty = (0.,) * len(keys)
    origin = (*empty, zero)
    prune = prune_frontier if len(keys) == 2 else prune_three_pool
    outgoing = defaultdict(list)
    for rules in program.incoming.values():
        for rule in rules:
            outgoing[rule.source].append(rule)
    layers = [set() for _ in range(program.horizon + 1)]
    root = start_at or (0, program.start)
    layers[root[0]].add(root[1])
    limits.states = 0
    for t, states in enumerate(layers):
        for state in states:
            limits.check()
            for r in outgoing[state]:
                if r.available(t, program.horizon):
                    layer = layers[t+r.ticks]
                    layer.add(r.target)
                    if r.risk:
                        layer.add(r.risk[1])

    @lru_cache(maxsize=8192)
    def invert(name, key, need):
        return minimum_entry(named[name], key, program.pools[key][1], need)

    named = {r.name:r for group in outgoing.values() for r in group}
    tables = {}
    for t, state in _frontier_rows(program, layers, tables, limits):
        limits.state()
        candidates = {empty: zero}

        def insert(key, score):
            if all(map(math.isfinite, key)):
                if key not in candidates or candidates[key] < score:
                    candidates[key] = score

        if state in program.levels and (t == program.horizon or program.by):
            reserve = program.reserves.get(state,{})
            insert(tuple(reserve.get(k, 0) for k in keys),
                   tuple(Fraction(int(state == g)) for g in program.levels))
        for r in outgoing[state]:
            if not r.available(t, program.horizon):
                continue
            end = t+r.ticks
            # A branch with insufficient funds still contributes its zero baseline.
            good = tables[end,r.target]
            bad = tables[end,r.risk[1]] if r.risk else [origin]
            p = r.risk[0] if r.risk else 0
            for left, right in product(good, bad):
                v, w = left[-1], right[-1]
                limits.state()
                score = tuple((1-p)*u + p*z for u,z in zip(v,w)) if p else v
                if score != zero:
                    needs = tuple(invert(r.name, k, max(left[i], right[i]))
                                  for i, k in enumerate(keys))
                    insert(needs, score)
        tables[t,state] = prune(candidates, limits, epsilon, stats)
    return tables


def policy(program, *, score_only=False, limits=None, nodes_out=None, engine="auto", first_only=False):
    """With first_only, return (score, first action name or None) without constructing the policy graph."""
    if first_only and (score_only or nodes_out is not None):
        raise ValueError("first_only requires a single policy result mode")
    limits = limits or Budget.for_horizon(program.horizon)
    limits.states = 0
    from retro_std.local import PolicySearch
    pools, goals, reserves = program.pools, program.levels, program.reserves
    solver = PolicySearch(program, limits.max_states, engine)
    root = (program.start, 0, tuple(v for v, _ in pools.values()))
    score, action = solver.evaluate(root, limits)
    if first_only:
        return score, action
    if score_only:
        return score
    lines = ["goal probabilities " + " ".join(f"{g}={brief(p)}" for g, p in zip(goals, score))]
    nodes = [root]
    ids = {root: 0}
    for i, node in enumerate(nodes):
        limits.check()
        node_score, action = solver.evaluate(node, limits)
        state, tick, balances = node
        label = f"#{i} tick={tick} state={state}"
        for k, v in zip(pools, balances):
            label += f" {k}={v:.8g}"
        if action is None:
            status = "accepted" if any(node_score) else "missed"
            if nodes_out is not None:
                final_balances = dict(zip(pools, balances))
                margins = {key: final_balances[key] - required
                           for key, required in reserves.get(state, {}).items()}
                nodes_out.append(dict(id=i, state=state, tick=tick, balances=final_balances,
                                      status=status, reserve_margins=margins))
            lines.append(f"{label} [{status}]")
            continue
        edges = solver.edges(node, action)
        branches = []
        transitions = []
        for p, child in edges:
            if child not in ids:
                if len(nodes) >= limits.max_states:
                    raise SearchLimit(f"policy graph exceeds --max-states {limits.max_states}")
                ids[child] = len(nodes)
                nodes.append(child)
            branches.append(f"{brief(p)} -> #{ids[child]}")
            transitions.append(dict(probability=rational_text(p), node=ids[child]))
        if nodes_out is not None:
            nodes_out.append(dict(id=i, state=state, tick=tick, balances=dict(zip(pools, balances)),
                                  action=action, outcomes=transitions))
        lines.append(f"{label} take {action} ({', '.join(branches)})")
    return score, lines


def size_resource(program, pool, threshold, limit, limits=None):
    """Find the least whole-unit top-up meeting the primary goal probability."""
    pools = program.pools
    limits = limits or Budget.for_horizon(program.horizon)
    if pool not in pools:
        raise ValueError(f"unknown resource {pool!r}")
    if not 0 < threshold <= 1 or not 0 <= limit <= 2**53:
        raise ValueError("expected a declared pool, probability in (0,1], and unit cap in [0,2^53]")
    initial, life = pools[pool]

    if len(pools) == 1 and all(not r.gains.get(pool, 0) for group in program.incoming.values() for r in group):
        curve, _ = primary_frontier(program, limits)
        required = next((amount for amount, p in curve if p >= threshold), math.inf)
        if initial >= required:
            return 0
        if initial + limit < required:
            return None
        low, high = 0, limit
        while high - low > 1:
            mid = (low + high) // 2
            if initial + mid >= required:
                high = mid
            else:
                low = mid
        return high

    from retro_std.local import LocalPlanner
    planner = LocalPlanner(program, capacity=limits.max_states)
    balances = {key: value for key, (value, _) in pools.items()}

    def meets(units):
        balances[pool] = initial + units
        scores, _ = planner.decide(program.start, 0, balances, limits=limits)
        return scores[0] >= threshold

    if meets(0):
        return 0
    # Overflow makes an action unavailable. Certify monotonicity on the
    # searched interval by bounding this pool across every possible history.
    upper = initial + limit
    _, incoming, _, _, horizon, _, _ = program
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
    decay = decay_step(life)
    gain = rule.gains.get(key, 0)
    if needed == math.inf:
        return math.inf
    if balance_after(floor, cost, decay, gain, rule.ticks) >= needed:
        return floor
    if balance_after(sys.float_info.max, cost, decay, gain, rule.ticks) < needed:
        return math.inf
    # Nonnegative IEEE-754 numbers and their unsigned bit patterns sort alike.
    low = int.from_bytes(struct.pack(">d", floor), "big")
    high = 0x7fefffffffffffff
    while high - low > 1:
        mid = (low + high) // 2
        value = struct.unpack(">d", mid.to_bytes(8, "big"))[0]
        if balance_after(value, cost, decay, gain, rule.ticks) >= needed:
            high = mid
        else:
            low = mid
    return struct.unpack(">d", high.to_bytes(8, "big"))[0]


def primary_frontier(program, limits, *, tables=None, start_at=None):
    """Return the exact single-pool primary success function on finite balances."""
    if len(program.pools) != 1:
        raise ValueError("--frontier requires exactly one resource pool")
    key, (_, life) = next(iter(program.pools.items()))
    goal = program.levels[0]
    horizon = program.horizon
    reserve = program.reserves.get(goal, {}).get(key, 0)
    outgoing = defaultdict(list)
    for group in program.incoming.values():
        for r in group:
            # A finite upper cutoff would invalidate a lower-threshold representation.
            high = balance_after(sys.float_info.max, r.costs.get(key, 0), decay_step(life),
                                 r.gains.get(key, 0), r.ticks)
            if not math.isfinite(high):
                raise ValueError("frontier cannot certify monotonicity: possible resource overflow")
            outcomes = [(Fraction(1), r.target)]
            if r.risk:
                p, alternate = r.risk
                outcomes = [(1-p, r.target), (p, alternate)]
            outgoing[r.source].append((r, outcomes))

    # Expand only time/state pairs reachable from the root ignoring balance.
    layers = [set() for _ in range(horizon + 1)]
    root = start_at or (0, program.start)
    layers[root[0]].add(root[1])
    for t, states in enumerate(layers):
        for state in states:
            limits.check()
            for r, outcomes in outgoing[state]:
                if r.available(t, horizon):
                    layers[t+r.ticks].update(dst for _, dst in outcomes)

    table = {} if tables is None else tables
    rows = sum(map(len, layers))
    limits.states = 0
    for t, state in _frontier_rows(program, layers, table, limits):
        stop = state == goal and (program.by or t == horizon)
        events = defaultdict(list)
        # For each action, pull each increase in successor success probability
        # back through its monotone resource transition.
        if stop:
            events[reserve].append((None, Fraction(1)))
        for r, outcomes in outgoing[state]:
            if not r.available(t, horizon):
                continue
            for p, dst in outcomes:
                previous = Fraction(0)
                for need, success in table[t+r.ticks, dst]:
                    limits.check()
                    if success > previous:
                        threshold = minimum_entry(r, key, life, need)
                        if math.isfinite(threshold):
                            events[threshold].append((r.name, p*(success-previous)))
                    previous = success
        scores = defaultdict(Fraction)
        curve = []
        maximum = Fraction(0)
        for level in sorted(events.keys() | {0.0}):
            limits.state()
            for action, delta in events[level]:
                scores[action] += delta
                maximum = max(maximum, scores[action])
            if not curve or curve[-1][1] != maximum:
                curve.append((level, maximum))
        table[t,state] = curve
    return table[root], rows


def epsilon_value(text):
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise argparse.ArgumentTypeError("expected a rational tolerance") from exc


def brief(p):
    if max(p.numerator.bit_length(), p.denominator.bit_length()) < 48:
        return str(p)
    if p > Fraction(1, 2):
        return "1 - " + display_mass(1-p)
    return display_mass(p)


def minimal_budgets(coords):
    """Yield the componentwise minima of lexicographically sorted balance tuples."""
    if not coords:
        return
    if len(coords[0]) == 1:
        yield coords[0]
        return
    if len(coords[0]) == 2:
        best_y = math.inf
        for point in coords:
            if point[1] < best_y:
                yield point
                best_y = point[1]
        return
    # With ascending x, dominance depends on the minimum z at y or below.
    ys = sorted({y for x, y, z in coords})
    rank = {v: i for i, v in enumerate(ys, 1)}
    minima = [math.inf] * (len(ys) + 1)
    for point in coords:
        _, y, z = point
        i = rank[y]
        while i and minima[i] > z:
            i -= i & -i
        if i:
            continue
        yield point
        i = rank[y]
        while i < len(minima):
            minima[i] = min(minima[i], z)
            i += i & -i


def probability_bands(points, epsilon):
    """Group by probability, retaining every incomparable entry pair in a band."""
    bands = []
    for coords, p in sorted(points, key=lambda item: item[1]):
        if not bands or p - bands[-1][0][1] > epsilon:
            bands.append([])
        bands[-1].append((coords, p))
    for band in bands:
        low, high = band[0][1], band[-1][1]
        for coords in minimal_budgets(sorted(c for c, _ in band)):
            yield coords, low, high


def run_frontier(program, args, limits):
    eps = args.epsilon
    relative = getattr(args, "pareto_epsilon", None)
    if len(program.pools) in (2, 3):
        primary = program._replace(levels=program.levels[:1])
        stats = {}
        table = pareto_tables(primary, limits, epsilon=relative or 0., stats=stats)
        points = table[0,program.start]
        keys = tuple(program.pools)
        balances = tuple(program.pools[k][0] for k in keys)
        rows = [(point[:-1], point[-1][0]) for point in points]
        current = max(p for coords, p in rows if all(a <= b for a,b in zip(coords, balances)))
        shown = probability_bands(rows, eps) if eps is not None else ((c,p,p) for c,p in rows)
        entries = []
        lines = [f"{primary.levels[0]} probability={brief(current)} root_points={len(points)}"]
        if relative is not None:
            lines.append(f"Approximate frontier: conservative lower bounds, relative tolerance={relative}, "
                         f"pruned_points={stats['pruned_points']}")
        for coords, lower, upper in shown:
            entry = dict(minimum_initial=dict(zip(keys,coords)), probability=rational_text(lower))
            label = brief(lower)
            if eps is not None:
                entry["upper"] = rational_text(upper)
                label += f" (band up to {brief(upper)})"
            entries.append(entry)
            requirements = ", ".join(f"{k} >= {v!r}" for k,v in zip(keys, coords))
            lines.append(f"{requirements}: {label}")
        doc = dict(query="frontier",engine="pareto_dp",goal=primary.levels[0],resources=keys,
                   probability_format="epsilon" if eps is not None else "exact",
                   probability_at_initial=rational_text(current), root_points=len(points),
                   displayed_points=len(entries),state_tick_pairs=len(table),breakpoints=entries)
        if relative is not None:
            doc.update(pareto_epsilon=relative, pruned_points=stats["pruned_points"],
                       solution="conservative_lower_bound")
        if eps is not None:
            doc["epsilon"] = str(eps)
        return lines, doc, 0
    if relative is not None:
        raise ValueError("--pareto-epsilon requires two or three resource pools")
    curve, rows = primary_frontier(program, limits)
    pool, (initial, _) = next(iter(program.pools.items()))
    idx = bisect_right([level for level, _ in curve], initial) - 1
    entries = []
    shown = (probability_bands((((level,), p) for level,p in curve), eps) if eps is not None
             else (((level,),p,p) for level,p in curve))
    for (level,), lower, upper in shown:
        entry = dict(minimum_initial=level, probability=rational_text(lower))
        if eps is not None:
            entry["upper"] = rational_text(upper)
        entries.append(entry)
    current = curve[idx][1]
    document = dict(query="frontier", engine="threshold_dp", goal=program.levels[0], resource=pool,
                    state_tick_pairs=rows, root_intervals=len(curve), displayed_intervals=len(entries),
                    probability_format="epsilon" if eps is not None else "exact",
                    probability_at_initial=rational_text(current), breakpoints=entries)
    if eps is not None:
        document["epsilon"] = str(eps)
    lines = [f"{program.levels[0]} probability={brief(current)} at {pool}={initial:g}",
             f"root_intervals={len(curve)} displayed_intervals={len(entries)}"]
    for entry in entries:
        level = entry["minimum_initial"]
        # Recover the original exact values, including very large rationals.
        start = bisect_right(curve, level, key=lambda item: item[0]) - 1
        label = brief(curve[start][1])
        if eps is not None:
            label += f" (lower bound, absolute error <= {eps})"
        lines.append(f"{pool} >= {level!r}: {label}")
    return lines, document, 0


def explain_failure(program, goal, limits=None):
    limits = limits or Budget.for_horizon(program.horizon)
    pools, incoming, start, _, horizon, reserves, by = program
    if horizon > 100:
        raise ValueError("path repair enumeration supports up to 100 ticks; use --frontier for single-pool thresholds")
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
                decay = decay_step(life)
                gain = rule.gains.get(k, 0)
                repaired[k] = balance_after(repaired[k], cost, decay, gain, rule.ticks)
                if not math.isfinite(repaired[k]):
                    return
                if failure is None:
                    actual[k] = balance_after(actual[k], cost, decay, gain, rule.ticks)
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

    for arrival in range(horizon + 1) if by else (horizon,):
        visit(goal, arrival, {k: reserves.get(goal, {}).get(k, 0) for k in pools}, ())
    if not matched:
        return [f"{goal}: no path from {start} within the declared time constraint ({horizon} ticks)"]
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


def solve(program, rng, limits=None, *, best=False, details=None, report_discarded=False, on_missed=None):
    limits = limits or Budget.for_horizon(program.horizon)
    pools, incoming, start, levels, horizon, reserves, by = program
    if horizon > 100:
        raise ValueError("history enumeration supports up to 100 ticks; use --frontier or --policy")
    edges = defaultdict(list)
    for group in incoming.values():
        for rule in group:
            weight = rule.weight
            if rule.risk is None:
                edges[rule.target].append((rule, rule.name, weight))
                continue
            probability, alternate = rule.risk
            for p, destination in ((1 - probability, rule.target), (probability, alternate)):
                edges[destination].append((rule, f"{rule.name}[{destination}]", weight * p))

    # At tick t every history has the common denominator scale**t.
    # Scale each edge by its duration so all inner-loop products are integers.
    scale = history_scale(program)
    denominator = 1
    integer_scores = scale is not None
    if integer_scores:
        for state, group in edges.items():
            edges[state] = [(r, label, m.numerator * (scale**r.ticks // m.denominator))
                            for r, label, m in group if r.ticks <= horizon]
        denominator = scale**horizon

    def candidates(state, remaining):
        limits.check()
        if remaining == 0:
            if state == start:
                yield (), {k: v for k, (v, _) in pools.items()}, 1
            return
        for rule, label, mass in edges[state]:
            if not rule.available(remaining - rule.ticks, horizon):
                continue
            for path, budget, score in candidates(rule.source, remaining - rule.ticks):
                after = advance(rule, budget, pools)
                if after is None:
                    continue
                yield path + (label,), after, score * mass

    def endings(state):
        for arrival in range(horizon + 1) if by else (horizon,):
            padding = scale ** (horizon-arrival) if integer_scores else 1
            for path, budget, score in candidates(state, arrival):
                yield path, budget, score * padding

    for rank, goal in enumerate(levels):
        highest = -math.inf
        total = 0
        count = 0
        for path, budget, score in endings(goal):
            if any(budget[k] < v for k, v in reserves.get(goal, {}).items()):
                continue
            # Gumbel-max samples from the normalized products of rule weights.
            total += score
            draw = score
            if not best:
                u = rng.random()
                while u == 0:
                    u = rng.random()
                log_score = math.log(score) if integer_scores else math.log(score.numerator) - math.log(score.denominator)
                draw = log_score - math.log(-math.log(u))
            count += 1
            if draw > highest:
                highest, chosen, chosen_mass = draw, (path, budget), score
        if count:
            if details is not None:
                details.update(mass=Fraction(chosen_mass, denominator), feasible_mass=Fraction(total, denominator),
                               conditional_probability=Fraction(chosen_mass, total))
                if report_discarded:
                    try:
                        complete = sum(m for state in set(edges) | {start}
                                       for _, _, m in candidates(state, horizon))
                        if by:
                            complete += sum(m * (scale**(horizon-t) if integer_scores else 1)
                                            for g in set(levels) for t in range(horizon)
                                            for _, b, m in candidates(g, t)
                                            if all(b[k] >= v for k,v in reserves.get(g, {}).items()))
                        details["discarded_complete_mass"] = Fraction(complete - total, denominator)
                    except SearchLimit:
                        details["discarded_complete_mass"] = None
            return QueryResult(goal, rank, count, *chosen)
        if on_missed is not None:
            on_missed(goal)
    return None


class Unreachable(Exception):
    pass


def read_rational(text):
    if text.startswith(("0x", "-0x")):
        n,d = text.split("/")
        return Fraction(int(n,16), int(d,16))
    if len(text) > 640:
        from decimal import Decimal
        n, _, d = text.partition("/")
        if n.lstrip("-").isdigit() and (d.isdigit() or "/" not in text):
            return Fraction(int(Decimal(n)), int(Decimal(d)) if d else 1)
    return Fraction(text)


# A fixed wire representation keeps fingerprints stable across Python versions.
_DECIMAL_LIMIT = 10**4300


def rational_text(value):
    n, d = value.numerator, value.denominator
    if abs(n) >= _DECIMAL_LIMIT or d >= _DECIMAL_LIMIT:
        return f"{hex(n)}/{hex(d)}"
    try:
        return str(value)
    except ValueError:
        # A host can set a shorter decimal string limit.
        from decimal import Decimal
        return str(Decimal(n)) if d == 1 else f"{Decimal(n)}/{Decimal(d)}"


def display_mass(value):
    exact = rational_text(value)
    if len(exact) <= 16:
        return exact
    from decimal import Decimal, localcontext
    with localcontext() as ctx:
        ctx.prec = 8
        return f"~{Decimal(value.numerator) / Decimal(value.denominator):.7g}"


def unit_cap(token):
    try:
        return int(token)
    except ValueError as exc:
        raise ValueError("MAX_UNITS must be a whole number") from exc


def run_size(program, args, limits):
    lines, document = [], {}
    pools, goals = program.pools.copy(), program.levels
    program = program._replace(pools=pools)
    pool, target, cap = args.size
    units = size_resource(program, pool, Fraction(target), unit_cap(cap), limits)
    if units is None:
        raise Unreachable(f"target {target} unreachable within {cap} extra units of {pool}")
    initial, life = pools[pool]
    if args.explain and units:
        previous = dict(pools, **{pool: (initial + units - 1, life)})
        below = policy(program._replace(pools=previous), score_only=True, limits=limits)[0]
        document["probability_one_unit_below"] = rational_text(below)
        lines.append(f"one fewer extra unit: {goals[0]} probability={brief(below)}")
    pools[pool] = initial + units, life
    document.update(minimum_extra=units, resource=pool, initial_balance=initial+units, target=target)
    lines.append(f"minimum_extra={units} {pool}={initial + units!r} target={target}")
    graph, data, code = run_policy(program, args, limits)
    return lines + graph, {**data, **document}, code


def run_policy(program, args, limits):
    lines, document = [], {}
    goals, incoming, horizon = program.levels, program.incoming, program.horizon
    nodes = []
    probabilities, graph = policy(program, limits=limits, nodes_out=nodes if args.json or args.explain else None)
    document.update(query="policy", probabilities=dict(zip(goals, map(rational_text, probabilities))), nodes=nodes)
    lines.extend(graph)
    if args.explain:
        # Propagate occupancy through the selected finite-horizon policy.
        arrivals = defaultdict(Fraction, {0: Fraction(1)})
        reasons = defaultdict(Fraction)
        blocked = {}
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
                        key = rule.name, pool
                        deficit = needed - balance
                        previous = blocked.get(key)
                        count = previous["node_count"] + 1 if previous else 1
                        if previous is None or deficit > previous["deficit"]:
                            blocked[key] = dict(node=node["id"], action=rule.name, resource=pool,
                                                available=balance, required=needed, deficit=deficit)
                        blocked[key]["node_count"] = count
            for edge in node.get("outcomes", ()):
                arrivals[edge["node"]] += probability * read_rational(edge["probability"])
            if "status" in node and (node["state"] != goals[0] or node["status"] != "accepted"):
                if node["tick"] < horizon and node["status"] != "accepted":
                    reason = "no legal action"
                elif node["status"] == "accepted":
                    reason = "fallback goal reached"
                elif node["state"] in goals:
                    reason = "terminal reserve missed"
                else:
                    reason = "non-goal terminal state"
                key = f"tick {node['tick']}, state {node['state']}: {reason}"
                reasons[key] += probability
        document["primary_misses"] = {key: rational_text(v) for key, v in reasons.items()}
        document["blocked_alternatives"] = list(blocked.values())
        lines.extend(f"primary miss {key}, probability={brief(v)}" for key, v in reasons.items())
        lines.extend("node #{node}: {action} needs {resource}={required:g}, available={available:.8g} (blocked at {node_count} nodes)"
                     .format(**item) for item in blocked.values())
    code = int(not any(probabilities))
    return lines, document, code


def run_history(program, args, limits, *, best):
    lines, document = [], {}
    stochastic = is_stochastic(program)
    if best and args.seed is not None:
        raise ValueError("--best does not take --seed")
    if best and stochastic and args.explain:
        raise ValueError("use --explain alone for a stochastic policy explanation")
    details = {}

    def explain_missed(goal):
        lines.extend(explain_failure(program, goal, limits))

    result = solve(program, random.Random(args.seed), limits, best=best,
                   details=details, report_discarded=args.mass_report,
                   on_missed=explain_missed if args.explain else None)
    if args.explain:
        document["explanation"] = list(lines)
    if result is None:
        document["error"] = "unreachable: all goal levels exhausted"
        return lines, document, 1
    goal, rank, count, path, budget = result
    document.update(query="best" if best else "sample", goal=goal, degradation=rank,
                    feasible_paths=count, path=path, balances=budget)
    document.update({k: rational_text(v) if v is not None else None for k,v in details.items()})
    lines.extend([f"goal={goal} degradation={rank} feasible_paths={count}",
                  " -> ".join(path) or "(initial state)"])
    if budget:
        lines.append(" ".join(f"{k}={v:.5g}" for k,v in budget.items()))
    lines.append(" ".join(f"{k}={brief(v) if k == 'conditional_probability' else display_mass(v)}" for k,v in details.items() if v is not None))
    if "discarded_complete_mass" in details and details["discarded_complete_mass"] is None:
        document["warning"] = "discarded mass unavailable: optional enumeration reached the search limit"
        if not args.json:
            print(document["warning"], file=sys.stderr)
    return lines, document, 0


def run_compare(program, args, limits):
    history_lines, history, history_code = run_history(program, args, limits, best=True)
    policy_lines, controller, policy_code = run_policy(program, args, limits)
    lines = ["Best history (conditional on feasibility)", *history_lines,
             "Optimal policy (goal probability from the start)", *policy_lines]
    if history_code:
        lines.insert(1, history["error"])
    return lines, dict(query="compare", best=history, policy=controller), max(history_code, policy_code)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("file", type=Path)
    frontend = cli.add_mutually_exclusive_group()
    frontend.add_argument("--check", action="store_true", help="check types and planning declarations without solving")
    frontend.add_argument("--compile", type=Path, metavar="PLAN.rir", help="check and write a standalone compiled plan")
    frontend.add_argument("--verify-optimization", type=Path, metavar="PLAN.rir",
                          help="check a compiled plan against the original model")
    cli.add_argument("--cache-dir", type=Path, metavar="DIR",
                     help="reuse checked builds in a local directory with --check or --compile")
    cli.add_argument("--optimize", action="store_true",
                     help="fold constants, eliminate unreachable actions and share policy scores")
    cli.add_argument("--seed", type=int)
    cli.add_argument("--explain", action="store_true", help="explain skipped goals and initial-resource repairs")
    cli.add_argument("--policy", action="store_true", help="compute an adaptive policy and exact goal probabilities")
    cli.add_argument("--compare", action="store_true", help="show the best history and optimal policy together")
    cli.add_argument("--frontier", action="store_true", help="primary success thresholds for one to three resource pools")
    cli.add_argument("--best", action="store_true", help="select the highest-mass feasible history")
    cli.add_argument("--mass-report", action="store_true", help="also enumerate discarded complete histories")
    cli.add_argument("--json", action="store_true", help="emit one machine-readable result")
    cli.add_argument("--version", action="version", version=__version__)
    cli.add_argument("--eval", action="store_true", help="evaluate and display emitted library values")
    cli.add_argument("--max-states", type=int, help="state budget per policy solve (adaptive default)")
    cli.add_argument("--timeout", type=float, default=8, help="search deadline in seconds (default 8)")
    cli.add_argument("--size", nargs=3, metavar=("POOL", "PROBABILITY", "MAX_UNITS"),
                     help="find a minimum whole-unit top-up for the first goal, then print its policy")
    cli.add_argument("--epsilon", type=epsilon_value, help="group frontier output within this absolute probability tolerance")
    cli.add_argument("--pareto-epsilon", type=float,
                     help="prune nearby equal-score multi-pool frontier points with a relative tolerance")
    args = cli.parse_args()
    if args.pareto_epsilon is not None and (not args.frontier or not 0 < args.pareto_epsilon < 1):
        cli.error("--pareto-epsilon requires --frontier and a finite tolerance strictly between zero and one")
    if args.epsilon is not None and (not args.frontier or not 0 < args.epsilon < 1):
        cli.error("--epsilon requires --frontier and a tolerance strictly between zero and one")
    lines, document = [], {}
    code = 0
    try:
        conversions = {}
        diagnostics = []
        if args.cache_dir and not (args.check or args.compile):
            raise ValueError("--cache-dir requires --check or --compile")
        if args.optimize and not (args.check or args.compile):
            raise ValueError("--optimize requires --check or --compile")
        if args.check or args.compile or args.verify_optimization:
            if (args.eval or args.policy or args.best or args.frontier or args.compare or args.size
                    or args.explain or args.mass_report or args.seed is not None):
                raise ValueError("choose a single compiler or execution mode")
            from retro_std.compiler import build, verify_build
            if args.verify_optimization:
                report = verify_build(args.file, args.verify_optimization)
            else:
                report = build(args.file, args.compile, conversions, diagnostics,
                               optimize=args.optimize, cache_dir=args.cache_dir)
            if args.json:
                print(json.dumps(dict(report, semantics=SEMANTICS, conversion=conversions, exit_code=0)))
            else:
                for message in report["warnings"]:
                    print(f"warning: {message}", file=sys.stderr)
                print(report["summary"])
                if "cache" in report:
                    status = "hit" if report["cache"]["hit"] else "miss"
                    timing = report["cache"]["timing_hit"]
                    detail = "" if timing is None else (" timing=hit" if timing else " timing=miss")
                    print(f"cache={status} dependencies={report['cache']['dependencies']}{detail}")
                if "optimization" in report:
                    stats = report["optimization"]
                    print(f"folded={stats['folded_expressions']} removed={len(stats['removed_actions'])} "
                          f"shared_states={stats['shared_states']} ignored_balance_slots={stats['ignored_balance_slots']}")
                for name, signature in report.get("signatures", {}).items():
                    args_text = " ".join(signature["arguments"])
                    print(f"{name} : {args_text} -> {signature['result']}")
                for name, kind in report.get("values", {}).items():
                    print(f"{name} : {kind}")
            return
        program = load_program(args.file, values_only=args.eval, conversions=conversions, diagnostics=diagnostics)
        for message in diagnostics:
            print(message, file=sys.stderr)
        if isinstance(program, Values):
            if args.compare or args.size or args.policy or args.explain or args.frontier or args.best or args.mass_report or args.seed is not None:
                raise ValueError("planning flags require a planning query")
            outputs = {name: external(value) for name, value in program.outputs.items()}
            if args.json:
                print(json.dumps(dict(query="eval", values=outputs, semantics=SEMANTICS, exit_code=0)))
            else:
                for name, value in outputs.items():
                    print(f"{name} = {json.dumps(value, ensure_ascii=True)}")
            return
        limits = Budget.for_horizon(program.horizon, args.max_states, args.timeout)
        stochastic = is_stochastic(program)
        control = args.policy or args.size or (args.explain and stochastic and not args.best)
        if args.frontier:
            if control or args.compare or args.best or args.explain or args.seed is not None or args.mass_report:
                raise ValueError("--frontier takes only output and budget options")
            lines, document, code = run_frontier(program, args, limits)
        elif args.compare:
            if control or args.best or args.explain or args.seed is not None or args.mass_report:
                raise ValueError("--compare takes only output and budget options")
            lines, document, code = run_compare(program, args, limits)
        elif control:
            if args.explain and stochastic and args.seed is not None and not (args.policy or args.size):
                raise ValueError("--explain computes exact outcome probabilities for stochastic programs. "
                                 "Omit --seed for the explanation, or omit --explain to sample a history.")
            if args.best or args.mass_report or args.seed is not None:
                raise ValueError("policy queries do not take --best, --mass-report or --seed")
            if args.size:
                lines, document, code = run_size(program, args, limits)
            else:
                lines, document, code = run_policy(program, args, limits)
        else:
            lines, document, code = run_history(program, args, limits, best=args.best)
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
        if code in (0, 1):
            document["decay"] = {k: decay_step(life) for k, (_, life) in program.pools.items()}
        document.update(semantics=SEMANTICS, conversion=conversions)
        print(json.dumps(dict(document, exit_code=code), ensure_ascii=True))
    else:
        if lines:
            print("\n".join(lines))
        if "error" in document:
            print(document["error"], file=sys.stderr)
    cli.exit(code)


if __name__ == "__main__":
    sys.modules["retro"] = sys.modules[__name__]
    main()
