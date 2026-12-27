"""Conservative equality of continuation scores for finite-horizon planning."""
from collections import Counter, defaultdict, deque

import retro


def cost_key(rule):
    """Integer and binary64 costs can subtract differently above 2**53."""
    return frozenset((name, type(value), value) for name, value in rule.costs.items())


def live_pools(program, actions, *, primary_only=False):
    """Find the resources that can affect future feasibility or acceptance."""
    parents = defaultdict(set)
    needed = defaultdict(set)
    needed[program.start] = set()
    for goal in program.levels:
        reserve = program.reserves.get(goal, {})
        needed[goal] = set(reserve) if not primary_only or goal == program.levels[0] else set()

    for state, rules in actions.items():
        for rule in rules:
            needed[state].update(rule.costs, rule.guards)
            parents[rule.target].add(state)
            if rule.risk:
                parents[rule.risk[1]].add(state)

    # Even a resource with no readers can cause a gain to overflow, disabling an action.
    if any(rule.gains for rules in actions.values() for rule in rules) and not retro.monotone_model(program):
        return dict.fromkeys(needed.keys() | parents.keys(), frozenset(program.pools))

    # A dependency crosses each edge at most once. In a pipeline, propagate
    # from later declarations first so most dependencies arrive together.
    pending = {state: pools.copy() for state, pools in needed.items() if pools}
    queue = deque(reversed(pending))
    while queue:
        state = queue.popleft()
        delta = pending.pop(state)
        for parent in parents[state]:
            added = delta - needed[parent]
            if added:
                needed[parent].update(added)
                if parent in pending:
                    pending[parent].update(added)
                else:
                    queue.append(parent)
                    pending[parent] = added
    return {state: frozenset(needed[state]) for state in needed.keys() | parents.keys()}


def _refine(partition, incoming):
    """Split blocks by labelled edge counts, queuing only the smaller pieces."""
    blocks = list(partition.values())
    owner = {node: i for i, block in enumerate(blocks) for node in block}
    queue = deque(range(len(blocks)))
    while queue:
        block = blocks[queue.popleft()]
        counts = defaultdict(Counter)
        for node in block:
            for label, parent in incoming.get(node, ()):
                counts[label][parent] += 1
        for predecessors in counts.values():
            groups = defaultdict(lambda: defaultdict(set))
            for node, count in predecessors.items():
                groups[owner[node]][count].add(node)
            for index, by_count in groups.items():
                remaining = blocks[index]
                pieces = list(by_count.values())
                if len(pieces) == 1 and len(pieces[0]) == len(remaining):
                    continue
                for piece in pieces:
                    remaining.difference_update(piece)
                if remaining:
                    pieces.append(remaining)
                # Previous counts for the whole block and the new smaller pieces
                # determine counts for the largest piece by subtraction.
                largest = max(pieces, key=len)
                blocks[index] = largest
                for piece in pieces:
                    if piece is not largest:
                        queue.append(len(blocks))
                        for node in piece:
                            owner[node] = len(blocks)
                        blocks.append(piece)
    return blocks


def analyze(program, *, primary_only=False):
    """Return score-cache representatives and live resources for every state.

    State names are strings. Integer action vertices keep the success and failure
    exits of each choice paired. Labels, handlers and history weights belong to
    the original policy and are intentionally absent from the score partition.
    """
    actions = defaultdict(list)
    incoming = defaultdict(list)
    partition = defaultdict(set)
    states = {program.start, *program.levels}
    for group in program.incoming.values():
        for rule in group:
            actions[rule.source].append(rule)
            states.update((rule.source, rule.target))
            if rule.risk:
                states.add(rule.risk[1])

    goals = set(program.levels)
    for state in states:
        partition[("state", state if state in goals else None)].add(state)

    vertex = 0
    for rules in actions.values():
        for rule in rules:
            shape = (rule.ticks, rule.window, cost_key(rule),
                     frozenset(rule.guards.items()), frozenset(rule.gains.items()),
                     rule.risk[0] if rule.risk else None)
            partition[shape].add(vertex)
            incoming[vertex].append(("choice", rule.source))
            incoming[rule.target].append(("success", vertex))
            if rule.risk:
                incoming[rule.risk[1]].append(("failure", vertex))
            vertex += 1

    representatives = {}
    for block in _refine(partition, incoming):
        if isinstance(next(iter(block)), str):
            canonical = program.start if program.start in block else min(block)
            representatives.update(dict.fromkeys(block, canonical))
    return representatives, live_pools(program, actions, primary_only=primary_only)
