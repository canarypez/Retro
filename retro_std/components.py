"""Expand finite planning components into scoped Retro rules and resource contracts."""
import re

IDENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*\Z")
PORTS = ("entry", "success", "failure")
MODIFIERS = {"bind", "duration", "risk", "require", "gain", "window"}


def check_templates(definitions):
    """Check references before expansion, including templates with no current caller."""
    for params, body in definitions.values():
        for loc, words in body:
            for token in words:
                for formal in re.findall(r"%([A-Za-z_]\w*)", token):
                    if formal not in params:
                        raise ValueError(f"{loc}: unknown component parameter %{formal}")
            if words[0] == "use":
                if len(words) < 6:
                    raise ValueError(f"{loc}: expected instance, component and three ports")
                child = words[2]
                if "%" not in child:
                    if child not in definitions:
                        raise ValueError(f"{loc}: unknown component {child!r}")
                    count = len(definitions[child][0])
                    if len(words) != 6 + count:
                        raise ValueError(f"{loc}: {child} expects {count} arguments")
            elif words[0] == "rule" and (len(words) < 7 or words[3] != "->" or words[5] != "weight"):
                raise ValueError(f"{loc}: expected rule ACTION SOURCE -> TARGET weight WEIGHT")


def expand(rows, *, type_info=None):
    rows = list(rows)
    if not any(raw.partition("#")[0].split()[:1] in (["component"], ["use"]) for _, raw in rows):
        return rows, []
    definitions = {}
    main = []
    current = None
    for loc, raw in rows:
        tokens = raw.partition("#")[0].split()
        if not tokens:
            continue
        head, *args = tokens
        if head == "component":
            if current or not args or not all(IDENT.fullmatch(x) for x in args):
                raise ValueError(f"{loc}: expected component NAME [PARAM ...]")
            current, *params = args
            if current in definitions or len(set(params)) != len(params):
                raise ValueError(f"{loc}: repeated component or parameter")
            definitions[current] = (params, [])
        elif head == "end":
            if not current or args:
                raise ValueError(f"{loc}: unexpected end")
            current = None
        elif current:
            if head not in MODIFIERS | {"rule", "use", "requires", "ensures"}:
                raise ValueError(f"{loc}: invalid component declaration {head}")
            definitions[current][1].append((loc, tokens))
        else:
            main.append((loc, raw))
    if current:
        raise ValueError(f"component {current} is missing end")
    if type_info is not None:
        check_templates(definitions)
        type_info["components"] = {name: params for name, (params, _) in definitions.items()}
    generated = []
    contracts = []
    used = set()

    def instantiate(loc, words, path, parents, outer_state, inherited):
        if len(words) < 6:
            raise ValueError(f"{loc}: expected use INSTANCE COMPONENT ENTRY SUCCESS FAILURE [ARG ...]")
        _, name, kind, *tail = words
        if not IDENT.fullmatch(name) or kind not in definitions:
            raise ValueError(f"{loc}: invalid instance name or unknown component {kind}")
        instance = path + name
        if instance in used or kind in parents:
            raise ValueError(f"{loc}: duplicate instance or recursive component {instance}")
        if len(parents) >= 100 or len(used) >= 10000:
            raise ValueError(f"{loc}: component expansion exceeds 100 levels or 10000 instances")
        used.add(instance)
        params, body = definitions[kind]
        ports = dict(zip(PORTS, map(outer_state, tail[:3])))
        if len(set(ports.values())) != 3 or len(tail[3:]) != len(params):
            raise ValueError(f"{loc}: {kind} requires distinct ports and {len(params)} arguments")
        bindings = dict(zip(params, tail[3:]))
        prefix = instance + "/"

        def state(token):
            if not IDENT.fullmatch(token):
                raise ValueError(f"{loc}: invalid component state {token}")
            return ports.get(token, prefix + token)

        def bind(match):
            formal = match[1]
            if formal not in bindings:
                raise ValueError(f"{loc}: unknown component parameter %{formal}")
            return bindings[formal]

        rules = []
        conditions = list(inherited)
        for origin, tokens in body:
            source = f"{origin} ({instance})"
            head, *args = [re.sub(r"%([A-Za-z_]\w*)", bind, w) for w in tokens]
            if head in ("requires", "ensures"):
                port = "entry" if head == "requires" else (args.pop(0) if args else "")
                if (head == "ensures" and port not in PORTS[1:]) or not args:
                    raise ValueError(f"{source}: invalid resource contract")
                conditions.append((source, head, ports[port], args))
            else:
                rules.append((source, head, args))
        for source, head, args in rules:
            if head == "use":
                if len(args) < 5 or args[2] in PORTS[1:]:
                    raise ValueError(f"{source}: a component exit cannot start a child")
                instantiate(source, [head,*args], prefix, (*parents,kind), state, conditions)
                continue
            if not args or not IDENT.fullmatch(args[0]):
                raise ValueError(f"{source}: expected a local action name")
            args[0] = prefix + args[0]
            if head == "rule":
                if len(args) < 6 or args[1] in PORTS[1:]:
                    raise ValueError(f"{source}: expected a rule starting inside the component")
                args[1], args[3] = state(args[1]), state(args[3])
                contracts.extend((args[0], *condition) for condition in conditions)
            elif head == "risk" and len(args) == 4:
                args[3] = state(args[3])
            if len(generated) >= 100000:
                raise ValueError(f"{source}: component expansion exceeds 100000 declarations")
            generated.append((source, " ".join([head,*args])))

    output = []
    for loc, raw in main:
        words = raw.partition("#")[0].split()
        if words[0] == "use":
            instantiate(loc, words, "__rc_/", (), lambda x: x, ())
        else:
            if "__rc_/" in raw.partition("#")[0]:
                raise ValueError(f"{loc}: __rc_/ is reserved for component instances")
            output.append((loc, raw))
    return output + generated, contracts


def apply_contracts(program, contracts, library, quantities, minimum_entry):
    actions = {r.name:r for group in program.incoming.values() for r in group}
    for name, loc, kind, port, args in contracts:
        rule = actions[name]
        try:
            text = library.substitute(loc, "require guard " + " ".join(args))
            amounts = quantities(text.split()[2:], program.pools)
            if kind == "requires" and rule.source != port:
                continue
            if kind == "ensures" and port not in (rule.target, rule.risk[1] if rule.risk else None):
                continue
            for key, amount in amounts.items():
                floor = amount if kind == "requires" else minimum_entry(rule,key,program.pools[key][1],amount)
                rule.guards[key] = max(floor, rule.guards.get(key,0))
        except ValueError as exc:
            raise ValueError(f"{loc}: {exc}") from exc
    return program
