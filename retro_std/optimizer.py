"""Time-safe rule elimination and semantic checks for the planning IR."""
from collections import defaultdict, deque
from copy import deepcopy
from .model import OptimizedProgram, history_scale, stochastic
from .sharing import analyze


def structure(program):
    """Collect the current rule objects and every state they mention."""
    states = {program.start, *program.levels}
    rules = [r for group in program.incoming.values() for r in group]
    for rule in rules:
        states.update((rule.source, rule.target))
        if rule.risk:
            states.add(rule.risk[1])
    return rules, states


def reachability(program):
    """Propagate possible ticks as bitsets, ignoring resource constraints."""
    rules, states = structure(program)
    outgoing = defaultdict(list)
    for rule in rules:
        outgoing[rule.source].append(rule)

    # Each state/tick pair needs propagation only once, including on retry loops.
    arrivals = defaultdict(int)
    arrivals[program.start] = 1
    queue = deque([(program.start, 1)])
    enabled = set()
    while queue:
        state, ticks = queue.popleft()
        for rule in outgoing[state]:
            first, last = rule.window
            last = min(last, program.horizon - rule.ticks)
            if first > last:
                continue
            allowed = ((1 << (last + 1)) - (1 << first)) & ticks
            if not allowed:
                continue
            enabled.add(rule.name)
            end = allowed << rule.ticks
            targets = (rule.target, rule.risk[1]) if rule.risk else (rule.target,)
            for target in targets:
                new = end & ~arrivals[target]
                if new:
                    arrivals[target] |= new
                    queue.append((target, new))

    return rules, states, arrivals, enabled


def optimize(program, *, timing=None):
    """Keep every temporally possible action, even a losing or unaffordable one."""
    rules, states, _, enabled = reachability(program) if timing is None else timing
    incoming = defaultdict(list)
    removed = []
    for rule in rules:
        if rule.name in enabled:
            incoming[rule.target].append(rule)
        else:
            removed.append(rule.name)
    reduced = deepcopy(program._replace(incoming=incoming))
    optimized = OptimizedProgram.wrap(reduced, stochastic(program), history_scale(program))
    representatives, live = analyze(optimized)
    report = dict(input_actions=len(rules), removed_actions=removed,
                  input_states=len(states), retained_states=len(representatives),
                  score_classes=len(set(representatives.values())),
                  shared_states=sum(s != rep for s, rep in representatives.items()),
                  ignored_balance_slots=sum(len(program.pools) - len(needed) for needed in live.values()))
    return optimized, report


def verify(original, candidate):
    """Check action traces at every structurally reachable tick, independently of balance."""
    if (original.start != candidate.start or original.horizon != candidate.horizon
            or original.levels != candidate.levels or original.by != candidate.by
            or list(original.pools.items()) != list(candidate.pools.items())
            or original.reserves != candidate.reserves):
        raise ValueError("initial conditions, resources or goals differ")

    original_rules = [r for group in original.incoming.values() for r in group]
    kept = [r for group in candidate.incoming.values() for r in group]
    names = {r.name for r in kept}
    expected = [r for r in original_rules if r.name in names]
    if [r.name for r in expected] != [r.name for r in kept]:
        raise ValueError("added or reordered actions")
    for before, after in zip(expected, kept):
        if before != after:
            raise ValueError(f"changed action {before.name!r}")
    # Equality alone would accept a change to the sign of a zero balance.
    from retro_proof import model_info
    retained = {target: [r for r in rules if r.name in names]
                for target, rules in original.incoming.items()}
    if model_info(original._replace(incoming=retained))[1] != model_info(candidate)[1]:
        raise ValueError("model fingerprint differs for retained actions")
    # Unlike the optimizer's bitsets, visit the original graph one time layer at a time.
    outgoing = defaultdict(list)
    for rule in original_rules:
        outgoing[rule.source].append(rule)
    layers = [set() for _ in range(original.horizon + 1)]
    layers[0].add(original.start)
    pairs = 0
    for tick, states in enumerate(layers):
        for state in states:
            pairs += 1
            for rule in outgoing[state]:
                if not rule.available(tick, original.horizon):
                    continue
                if rule.name not in names:
                    raise ValueError(f"removed reachable action {rule.name!r} at tick {tick}")
                future = layers[tick + rule.ticks]
                future.add(rule.target)
                if rule.risk:
                    future.add(rule.risk[1])
        states.clear()
    if stochastic(original) != stochastic(candidate) or history_scale(original) != history_scale(candidate):
        raise ValueError("history sampling or explanation mode differs")
    return dict(verified=True, state_tick_pairs=pairs, removed=len(original_rules)-len(kept))
