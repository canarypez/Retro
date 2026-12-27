"""Generate and independently check finite-horizon primary-goal certificates."""
import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path

import retro


def model_info(program):
    actions = defaultdict(list)
    rules = []
    for group in program.incoming.values():
        for rule in group:
            actions[rule.source].append(rule)
            fields = asdict(rule)
            if rule.handler is None:
                # Keep fingerprints of pre-binding model certificates stable.
                del fields["handler"]
            rules.append(fields)
    data = [program.start, program.horizon, program.by, program.levels, list(program.pools.items()),
            program.reserves, sorted(rules, key=lambda r: r["name"])]
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, default=retro.rational_text).encode()).hexdigest()
    return actions, digest


def branches(program, actions, key):
    state, tick, balances = key
    budget = dict(zip(program.pools, balances))
    for rule in actions[state]:
        if not rule.available(tick, program.horizon):
            continue
        after = retro.advance(rule, budget, program.pools)
        if after is None:
            continue
        outcomes = [(Fraction(1), rule.target)]
        if rule.risk:
            p, alt = rule.risk
            outcomes = [(1-p, rule.target), (p, alt)]
        yield rule.name, [(p, (dst, tick+rule.ticks, tuple(after.values()))) for p,dst in outcomes]


def stop_score(program, key):
    state, tick, balances = key
    return int(state == program.levels[0] and (program.by or tick == program.horizon)
               and all(dict(zip(program.pools, balances))[k] >= v
                       for k,v in program.reserves.get(state, {}).items()))


def root(program):
    return program.start, 0, tuple(v for v,_ in program.pools.values())


def header(program, digest, depth):
    return dict(schema=1, semantics=retro.SEMANTICS, model_sha256=digest,
                goal=program.levels[0], cutoff_tick=depth)


def produce(program, depth=None, max_nodes=50000):
    depth = program.horizon if depth is None else depth
    if not 0 <= depth <= program.horizon or max_nodes < 1:
        raise ValueError("invalid cutoff or node limit")
    actions, digest = model_info(program)
    keys = [root(program)]
    ids = {keys[0]:0}
    nodes = []
    for state,tick,balances in keys:
        key = (state,tick,balances)
        edges = {}
        if tick < depth:
            for name, outcomes in branches(program, actions, key):
                row = []
                for p,child in outcomes:
                    if child not in ids:
                        if len(keys) >= max_nodes:
                            raise ValueError("certificate node limit exceeded; lower --cutoff or raise --max-nodes")
                        ids[child] = len(keys)
                        keys.append(child)
                    row.append([retro.rational_text(p), ids[child]])
                edges[name] = row
        nodes.append(dict(state=state,tick=tick,balances=list(balances),actions=edges))
    scores = {}
    for i in sorted(range(len(keys)), key=lambda i:keys[i][1], reverse=True):
        node = nodes[i]
        lo = hi = stop_score(program,keys[i])
        choice = None
        if depth <= node["tick"] < program.horizon:
            hi = 1
        for name, edges in node["actions"].items():
            a,b = (sum(retro.read_rational(p)*scores[j][k] for p,j in edges) for k in (0,1))
            if a > lo:
                lo,choice = a,name
            hi = max(hi,b)
        scores[i] = lo,hi
        node.update(choice=choice,lower=retro.rational_text(lo),upper=retro.rational_text(hi))
    return dict(**header(program,digest,depth), nodes=nodes)


def check(program, proof):
    """Check supplied witnesses and upper-bound inequalities; never invoke a planner."""
    actions,digest = model_info(program)
    depth = proof["cutoff_tick"]
    if type(depth) != int or not 0 <= depth <= program.horizon:
        raise ValueError("invalid cutoff")
    if any(proof.get(k) != v for k,v in header(program,digest,depth).items()):
        raise ValueError("certificate model or format mismatch")
    nodes = proof["nodes"]
    if not isinstance(nodes,list) or not nodes:
        raise ValueError("missing root")
    keys, scores = [], []
    for node in nodes:
        x = node["balances"]
        if (type(node["tick"]) != int or not 0 <= node["tick"] <= program.horizon
                or not isinstance(node["state"],str) or not isinstance(x,list)
                or len(x) != len(program.pools) or any(type(v) not in (int,float) for v in x)):
            raise ValueError("invalid node")
        keys.append((node["state"],node["tick"],tuple(x)))
        lo,hi = map(retro.read_rational,(node["lower"],node["upper"]))
        if not 0 <= lo <= hi <= 1:
            raise ValueError("invalid probability interval")
        scores.append((lo,hi))
    ids = {key:i for i,key in enumerate(keys)}
    if len(keys) != len(ids) or keys[0] != root(program):
        raise ValueError("invalid initial balance, state or duplicate node")
    reached = {0}
    for i in sorted(range(len(keys)),key=lambda i:keys[i][1]):
        if i not in reached:
            raise ValueError("extraneous node")
        key,node = keys[i],nodes[i]
        lo,hi = scores[i]
        stop = stop_score(program,key)
        choice = node["choice"]
        witness = stop if choice is None else None
        if hi < stop or (depth <= key[1] < program.horizon and hi != 1):
            raise ValueError("invalid stopping or cutoff bound")
        expected = {}
        if key[1] < depth:
            for name, outcomes in branches(program,actions,key):
                edges = [(p,ids[child]) for p,child in outcomes]
                expected[name] = [[retro.rational_text(p),j] for p,j in edges]
                reached.update(j for _,j in edges)
                if choice == name:
                    witness = sum(p*scores[j][0] for p,j in edges)
                if hi < sum(p*scores[j][1] for p,j in edges):
                    raise ValueError("upper bound excludes a feasible action")
        if json.dumps(expected,sort_keys=True) != json.dumps(node["actions"],sort_keys=True):
            raise ValueError("action, branch probability or destination mismatch")
        if witness != lo:
            raise ValueError("policy does not establish the claimed lower bound")
    return scores[0]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode",choices=("make","check"))
    cli.add_argument("model",type=Path)
    cli.add_argument("certificate",type=Path)
    cli.add_argument("--cutoff",type=int)
    cli.add_argument("--max-nodes",type=int,default=50000)
    cli.add_argument("--target",type=Fraction)
    args = cli.parse_args()
    try:
        if args.target is not None and not 0 <= args.target <= 1:
            raise ValueError("target must lie in [0,1]")
        program = retro.load_program(args.model)
        if args.mode == "make":
            proof = produce(program,args.cutoff,args.max_nodes)
        else:
            proof = json.loads(args.certificate.read_text(encoding="utf-8"))
        lo,hi = check(program,proof)
        if args.mode == "make":
            with args.certificate.open("x",encoding="utf-8") as out:
                json.dump(proof,out)
        result = dict(goal=program.levels[0], lower=retro.rational_text(lo),
                      upper=retro.rational_text(hi),nodes=len(proof["nodes"]))
        if args.target is not None:
            result["target_status"] = ("achievable" if lo >= args.target else
                                       "unreachable" if hi < args.target else "undetermined")
        print(json.dumps(result))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError) as exc:
        cli.exit(2,f"certificate error: {exc}\n")


if __name__ == "__main__":
    main()

