"""Exact, reusable policy decisions at absolute ticks, with a bounded point cache."""
from bisect import bisect_right
from collections import defaultdict, OrderedDict
from copy import deepcopy
from fractions import Fraction
import math

import retro
from .sharing import analyze, cost_key, live_pools


def _amount(value):
    if type(value) not in (float, int):
        return retro.number(str(value))
    try:
        if value >= 0 and math.isfinite(value):
            return value
    except OverflowError:
        pass
    raise ValueError("balances must be finite and nonnegative")


def outcomes(rule, tick, after):
    """Return concrete child snapshots in success then failure order."""
    end = tick + rule.ticks
    balances = tuple(after.values())
    if not rule.risk:
        return [(1, (rule.target, end, balances))]
    p, alternate = rule.risk
    return [(1 - p, (rule.target, end, balances)), (p, (alternate, end, balances))]


class PolicySearch:
    """Internal solver. The caller owns the model and keeps it fixed during a search."""

    def __init__(self, program, capacity, engine="auto", *, local=False):
        if engine not in ("point", "auto", "shared"):
            raise ValueError("expected engine='auto', 'shared' or 'point'")
        self.model = program
        self.capacity = capacity
        self.cache = OrderedDict()
        self.actions = defaultdict(list)
        self.rules = {}
        self.states = {program.start, *program.levels}
        for group in program.incoming.values():
            for rule in group:
                self.actions[rule.source].append(rule)
                self.rules[rule.name] = rule
                self.states.update((rule.source, rule.target))
                if rule.risk:
                    self.states.add(rule.risk[1])
        self.zero = (Fraction(0),) * len(program.levels)
        self.hits = self.evaluations = self.table_builds = 0
        self.tables = None
        n = len(program.pools)
        self.use_tables = (engine == "auto" and program.horizon > 10
                           and ((n == 1 and len(program.levels) == 1) or n in (2, 3))
                           and retro.monotone_model(program))
        self.aliases = {}
        self.project = {}
        if self.use_tables:
            return
        if engine == "shared" or (engine == "auto" and isinstance(program, retro.OptimizedProgram)):
            self.aliases, live = analyze(program)
        elif local or (engine == "auto" and program.horizon > 100):
            live = live_pools(program, self.actions)
        else:
            return
        self.project = {state: tuple(i for i, k in enumerate(program.pools) if k in needed)
                        for state, needed in live.items() if len(needed) < n}

    def _prepare(self, state, tick, limits):
        if not self.use_tables or (self.tables is not None and (tick, state) in self.tables):
            return
        if self.model.horizon - tick <= 10:
            return
        # Build only the suffix reachable from the first observation. Publish
        # after success so a failed attempt cannot leave a partial index.
        root = (tick, state)
        if len(self.model.pools) == 1:
            tables = {}
            retro.primary_frontier(self.model, limits, tables=tables, start_at=root)
        else:
            tables = retro.pareto_tables(self.model, limits, start_at=root)
        self.tables = tables
        self.table_builds += 1

    def _lookup(self, node, *, decision=False):
        state, tick, balances = node
        if not decision and self.tables is not None:
            curve = self.tables.get((tick, state))
            if curve is not None:
                self.hits += 1
                if len(balances) == 1:
                    i = bisect_right(curve, balances[0], key=lambda row: row[0])
                    return None, ((curve[i-1][1],), None)
                score = max(row[-1] for row in curve if all(a <= b for a, b in zip(row, balances)))
                return None, (score, None)
        if state in self.project:
            balances = tuple(balances[i] for i in self.project[state])
        # Python compares integral floats and ints as equal, yet subtracting
        # a large integer cost can round differently in the two numeric paths.
        if any(type(v) is int for v in balances):
            balances = tuple((v,) if type(v) is int else v for v in balances)
        key = self.aliases.get(state, state), tick, balances
        cached = self.cache.get(key)
        if decision and cached is not None and cached[0] != state:
            # Only scores are interchangeable. An action belongs to the state
            # where it was selected, including its own tie break and binding.
            key = state, tick, balances, "decision"
            cached = self.cache.get(key)
        if cached is None:
            return key, None
        self.hits += 1
        self.cache.move_to_end(key)
        return key, cached[1]

    def _frame(self, node, limits):
        """Yield one unresolved successor at a time, then return the Bellman optimum."""
        limits.state()
        self.evaluations += 1
        state, tick, balances = node
        model = self.model
        budget = dict(zip(model.pools, balances))
        best = self.zero
        choice = None
        if tick == model.horizon or model.by:
            if all(budget[k] >= v for k, v in model.reserves.get(state, {}).items()):
                best = tuple(Fraction(int(state == goal)) for goal in model.levels)
            if tick == model.horizon:
                return best, None
        for rule in self.actions.get(state, ()):
            limits.check()
            if not rule.available(tick, model.horizon):
                continue
            after = retro.advance(rule, budget, model.pools)
            if after is None:
                continue
            edges = outcomes(rule, tick, after)
            score = yield edges[0][1]
            if rule.risk:
                p, child = edges[1]
                other = yield child
                score = tuple((1-p)*a + p*b for a, b in zip(score, other))
            if score > best or (score == best and (not any(best) if choice is None else rule.name < choice)):
                best, choice = score, rule.name
        return best, choice

    def evaluate(self, root, limits):
        """Use an explicit stack so a thousand ticks need no host recursion."""
        limits.check()
        key, result = self._lookup(root, decision=True)
        if result is not None:
            return result
        self._prepare(root[0], root[1], limits)
        stack = [(key, root[0], self._frame(root, limits))]
        score = None
        while stack:
            key, state, frame = stack[-1]
            try:
                child = frame.send(score)
            except StopIteration as finished:
                result = finished.value
                stack.pop()
                self.cache[key] = (state, result)
                if len(self.cache) > self.capacity:
                    self.cache.popitem(last=False)
                score = result[0]
            else:
                child_key, cached = self._lookup(child)
                if cached is None:
                    stack.append((child_key, child[0], self._frame(child, limits)))
                    score = None
                else:
                    score = cached[0]
        return result

    def edges(self, node, name):
        """Recompute the selected transition with all original balances for rendering."""
        _, tick, balances = node
        rule = self.rules[name]
        after = retro.advance(rule, dict(zip(self.model.pools, balances)), self.model.pools)
        return outcomes(rule, tick, after)


class LocalPlanner:
    """A snapshot for repeated decisions under new observations. Use one per worker."""

    def __init__(self, program, *, capacity=200_000):
        if not isinstance(program, retro.Program):
            raise ValueError("a planning model is required")
        if type(capacity) is not int or capacity < 1:
            raise ValueError("capacity must be a positive integer")
        self._search = PolicySearch(deepcopy(program), capacity, local=True)

    @property
    def _model(self):
        """Internal snapshot shared with the runtime for consistent dispatch and replay."""
        return self._search.model

    @property
    def stats(self):
        """Cumulative counters, excluding generation of a full policy graph."""
        engine = self._search
        return dict(evaluations=engine.evaluations, hits=engine.hits,
                    cached=len(engine.cache), table_builds=engine.table_builds)

    def clear(self):
        """Release memoized results and tables while keeping the compiled model."""
        self._search.cache.clear()
        self._search.tables = None

    def update(self, program):
        """Switch snapshots, keeping entries outside the changed states' dependency graph."""
        if not isinstance(program, retro.Program):
            raise ValueError("a planning model is required")
        old = self._search
        new = PolicySearch(deepcopy(program), old.capacity, local=True)
        before, after = old.model, new.model

        def settings(model):
            # Initial amounts are supplied by each observation. Half-lives and
            # declaration order determine how every cached balance is interpreted.
            return (model.horizon, model.by, model.levels,
                    [(key, life) for key, (_, life) in model.pools.items()])

        states = old.states | new.states
        if settings(before) != settings(after) or old.use_tables != new.use_tables:
            changed = states
        else:
            changed = old.states ^ new.states
            for state in old.states & new.states:
                left, right = old.actions.get(state, []), new.actions.get(state, [])
                if (left != right or any(cost_key(a) != cost_key(b) for a, b in zip(left, right))
                        or before.reserves.get(state) != after.reserves.get(state)
                        or old.project.get(state) != new.project.get(state)
                        or old.aliases.get(state, state) != new.aliases.get(state, state)):
                    changed.add(state)
            # Follow both risk exits and the previous graph as well as the
            # replacement graph. A deleted edge must invalidate its ancestors.
            if changed:
                parents = defaultdict(set)
                for search in (old, new):
                    for rule in search.rules.values():
                        parents[rule.target].add(rule.source)
                        if rule.risk:
                            parents[rule.risk[1]].add(rule.source)
                queue = list(changed)
                for child in queue:
                    for parent in parents[child]:
                        if parent not in changed:
                            changed.add(parent)
                            queue.append(parent)

        new.hits, new.evaluations, new.table_builds = old.hits, old.evaluations, old.table_builds
        if not changed:
            new.tables, new.cache = old.tables, old.cache
        else:
            for key, value in old.cache.items():
                if key[0] not in changed and value[0] not in changed:
                    new.cache[key] = value
        self._search = new
        return dict(invalidated_states=len(changed), retained=len(new.cache),
                    discarded=len(old.cache) - len(new.cache), tables_retained=new.tables is not None)

    def decide(self, state, tick, balances, *, limits=None):
        """Return (exact ordered goal probabilities, next action or None)."""
        model = self._search.model
        if not isinstance(state, str) or state not in self._search.states:
            raise ValueError("unknown planning state")
        if type(tick) is not int or not 0 <= tick <= model.horizon:
            raise ValueError("tick must be an integer within the horizon")
        if not isinstance(balances, dict) or balances.keys() != model.pools.keys():
            raise ValueError("supply exactly one balance per declared resource")
        coords = tuple(_amount(balances[key]) for key in model.pools)
        limits = limits or retro.Budget.for_horizon(model.horizon - tick)
        limits.states = 0
        return self._search.evaluate((state, tick, coords), limits)
