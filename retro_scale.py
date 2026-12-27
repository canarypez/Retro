"""Incrementally bound the best primary-goal probability at the initial budget."""
import argparse
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import time

import retro
from retro_proof import branches, root, stop_score

from retro_std.sharing import analyze, live_pools


@dataclass
class Node:
    key: tuple
    lower: Fraction
    upper: Fraction
    actions: list | None = None
    choice: str | None = None
    next_child: int | None = None


class Planner:
    """A reusable search for one immutable snapshot of a compiled Retro model."""

    def __init__(self, program, *, share=True):
        self.program = deepcopy(program)
        self.actions = defaultdict(list)
        for group in self.program.incoming.values():
            for rule in group:
                self.actions[rule.source].append(rule)
        self.aliases = {}
        if share and isinstance(program, retro.OptimizedProgram):
            self.aliases, self.live = analyze(self.program, primary_only=True)
        else:
            self.live = live_pools(self.program, self.actions, primary_only=True) if share else None
        self.nodes = []
        self.ids = {}
        self.expanded = 0
        self.hits = 0
        self.intern(root(self.program))

    def intern(self, key):
        state, tick, balances = key
        if self.live is not None:
            relevant = self.live[state]
            balances = tuple(v if pool in relevant else 0.0
                             for pool,v in zip(self.program.pools, balances))
            state = self.aliases.get(state, state)
            key = state, tick, balances
        if key in self.ids:
            self.hits += 1
            return self.ids[key]
        index = len(self.nodes)
        self.ids[key] = index
        lower = Fraction(stop_score(self.program, key))
        terminal = tick == self.program.horizon or not self.actions[state]
        self.nodes.append(Node(key, lower, lower if terminal else Fraction(1)))
        return index

    def update(self, node):
        # Every incomplete action has a feasible lower and an optimistic upper.
        best_upper = node.lower
        child = None
        for name, edges in node.actions:
            low = high = Fraction(0)
            uncertainty = Fraction(0)
            candidate = None
            for p, index in edges:
                successor = self.nodes[index]
                low += p * successor.lower
                high += p * successor.upper
                width = p * (successor.upper - successor.lower)
                if width > uncertainty:
                    uncertainty, candidate = width, index
            if low > node.lower:
                node.lower, node.choice = low, name
            if high > best_upper:
                best_upper, child = high, candidate
        node.upper = best_upper
        node.next_child = child

    def refine(self, expansions, *, gap=0, seconds=None):
        """Spend at most this many additional expansions, preserving all previous work."""
        gap = Fraction(gap)
        if type(expansions) != int or expansions < 0 or not 0 <= gap <= 1:
            raise ValueError("expected nonnegative expansions and gap in [0,1]")
        if seconds is not None and not 0 < seconds < float("inf"):
            raise ValueError("seconds must be positive and finite")
        deadline = None if seconds is None else time.monotonic() + seconds
        target = self.expanded + expansions
        initial = self.nodes[0]
        while self.expanded < target and initial.upper - initial.lower > gap:
            if deadline is not None and time.monotonic() >= deadline:
                break
            path = []
            node = initial
            # A shared descendant may already have improved through another parent.
            while node.actions is not None and node.lower < node.upper:
                path.append(node)
                node = self.nodes[node.next_child]
            if node.lower < node.upper:
                node.actions = [(name, [(p,self.intern(key)) for p,key in outcomes])
                                for name,outcomes in branches(self.program,self.actions,node.key)]
                self.expanded += 1
                self.update(node)
            for ancestor in reversed(path):
                previous = ancestor.lower, ancestor.upper
                self.update(ancestor)
                if previous == (ancestor.lower, ancestor.upper):
                    break
        return initial.lower, initial.upper


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model",type=Path)
    cli.add_argument("--steps",type=int,nargs="+",default=[1000],
                     help="additional expansion budgets, one JSON line per stage")
    cli.add_argument("--gap",type=retro.epsilon_value,default=Fraction(0))
    cli.add_argument("--seconds",type=float,help="soft time budget per stage")
    args = cli.parse_args()
    try:
        program = retro.load_program(args.model)
        if not isinstance(program, retro.Program) or min(args.steps) < 0:
            raise ValueError("expected a planning model and nonnegative steps")
        planner = Planner(program)
        for steps in args.steps:
            lo,hi = planner.refine(steps,gap=args.gap,seconds=args.seconds)
            print(json.dumps(dict(goal=program.levels[0],lower=retro.rational_text(lo),
                                  upper=retro.rational_text(hi), gap=retro.rational_text(hi-lo),
                                  action=planner.nodes[0].choice,expanded=planner.expanded,
                                  states=len(planner.nodes),cache_hits=planner.hits)),flush=True)
    except (OSError,ValueError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
