"""Compile dependency-aware queues into ordinary resource-constrained Retro rules."""
from collections import defaultdict
from fractions import Fraction
from graphlib import CycleError, TopologicalSorter
from heapq import heappop, heappush
import re

from . import Queue


def compile_worklist(library, parse_planning):
    rows, templates = [], []
    caps = None
    source = schedule = None
    actions, deps, retries = {}, {}, {}
    for loc, raw in library.planning:
        tokens = raw.partition("#")[0].split()
        if tokens[0] == "worklist":
            if source is not None or len(tokens) != 2 or not tokens[1].startswith("$"):
                raise ValueError(f"{loc}: expected one worklist $QUEUE declaration")
            queue = library.value(tokens[1][1:])
            if not isinstance(queue, Queue):
                raise ValueError(f"{loc}: worklist requires a queue")
            source = tuple(queue)
            if any(not isinstance(x, str) or not re.fullmatch(r"[A-Za-z_]\w*", x) for x in source):
                raise ValueError(f"{loc}: tasks must have identifier names")
            continue
        tokens = library.substitute(loc, raw).split()
        match tokens:
            case ["worklimit", states, transitions] if caps is None:
                if not all(n.isascii() and n.isdigit() and int(n)>0 for n in (states, transitions)):
                    raise ValueError(f"{loc}: expected positive state and transition limits")
                caps = int(states), int(transitions)
            case ["bind", *_]:
                templates.append((loc, " ".join(tokens)))
            case ["attempt", name, task, "duration", ticks, "success", chance, *costs]:
                try:
                    duration, p = int(ticks), Fraction(chance)
                except (ValueError, ZeroDivisionError) as exc:
                    raise ValueError(f"{loc}: invalid duration or success probability") from exc
                if name in actions or not 1 <= duration <= 1000 or not 0 <= p <= 1:
                    raise ValueError(f"{loc}: duplicate action or invalid attempt bounds")
                actions[name] = task, duration, p, costs
                templates.append((loc, " ".join(["rule",name,"s","->","g","weight","1",*costs])))
            case ["depends", task, "on", *parents] if parents and task not in deps:
                deps[task] = set(parents)
            case ["retries", task, n] if task not in retries and n.isascii() and n.isdigit() and int(n)<=1000:
                retries[task] = int(n)
            case ["schedule", mode] if mode in ("fifo","choose") and schedule is None:
                schedule = mode
            case ["resource" | "horizon", *_]:
                rows.append((loc, " ".join(tokens)))
            case _:
                raise ValueError(f"{loc}: invalid or duplicate worklist declaration: {' '.join(tokens)}")
    if source is None:
        raise ValueError("attempt requires worklist $QUEUE")
    tasks = set(source)
    specified = {a[0] for a in actions.values()} | deps.keys() | retries.keys()
    specified.update(parent for parents in deps.values() for parent in parents)
    if specified - tasks:
        raise ValueError(f"unknown worklist tasks: {sorted(specified - tasks)}")
    missing = tasks - {a[0] for a in actions.values()}
    if missing:
        raise ValueError(f"no attempt defined for {sorted(missing)}")
    try:
        tuple(TopologicalSorter(deps).static_order())
    except CycleError as exc:
        raise ValueError("task dependency cycle: " + " -> ".join(exc.args[1])) from exc

    def state(q):
        def entry(task, used):
            return task + ("~" if used == 1 else f"~{used}" if used else "")
        return "fifo:" + ",".join(entry(*job) for job in q) if q else "done"

    initial = tuple((task, 0) for task in source)
    header = [("<worklist>", "start " + state(initial)), ("<worklist>", "want done")]
    program = parse_planning(rows + header + templates)
    bindings = {r.name: r.handler for group in program.incoming.values() for r in group if r.handler}
    by_task = defaultdict(list)
    for name, (task, duration, p, costs) in actions.items():
        by_task[task].append((name, duration, p, costs))
    state_cap, edge_cap = caps or (10000, 100000)
    agenda = [(0, initial)]
    earliest = {initial: 0}
    generated = 0
    while agenda:
        tick, q = heappop(agenda)
        if tick != earliest[q] or tick == program.horizon:
            continue
        pending = {task for task, _ in q}
        for i, (task, used) in enumerate(q):
            if deps.get(task, set()) & pending:
                continue
            rest = q[:i] + q[i+1:]
            for name, duration, probability, costs in by_task[task]:
                end = tick + duration
                if end > program.horizon:
                    continue
                fail = rest + ((task, used+1),) if used < retries.get(task, 1) else None
                dst = state(rest)
                alt = "failed" if fail is None else state(fail)
                origin = state(q)
                label = f"{name}@{origin}" + (f":slot{i}" if schedule == "choose" else "")
                generated += 1
                if generated > edge_cap:
                    raise ValueError(f"worklist exceeds {edge_cap} transitions; adjust worklimit or narrow the model")
                header.append(("<worklist>", " ".join(["rule",label,origin,"->",dst if probability else alt,"weight","1",*costs])))
                header.append(("<worklist>", f"duration {label} {duration}"))
                if name in bindings:
                    header.append(("<worklist>", f"bind {label} {bindings[name]}"))
                if 0 < probability < 1:
                    header.append(("<worklist>", f"risk {label} {1-probability} -> {alt}"))
                for child, possible in ((rest, probability > 0), (fail, probability < 1)):
                    if possible and child is not None and end < earliest.get(child, program.horizon+1):
                        earliest[child] = end
                        if len(earliest) > state_cap:
                            raise ValueError(f"worklist exceeds {state_cap} queue states; adjust worklimit or narrow the model")
                        heappush(agenda, (end, child))
            if schedule != "choose":
                break
    return parse_planning(rows + header)
