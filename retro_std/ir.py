"""Portable, data-only representation of a fully expanded Retro planning model."""
from collections import defaultdict
from hashlib import sha256
from fractions import Fraction
import json
import math
import re

import retro
from retro_proof import model_info
from .model import OptimizedProgram, history_scale, stochastic

FORMAT = "retro-ir"
SCHEMA = 1
OPTIMIZED_SCHEMA = 2


def schema(program):
    return OPTIMIZED_SCHEMA if isinstance(program, OptimizedProgram) else SCHEMA


def _restore_optimization(program, options):
    _fields(options, "source_stochastic history_scale")
    risky = options["source_stochastic"]
    if type(risky) is not bool or (not risky and stochastic(program)):
        raise ValueError("inconsistent source risk flag")
    scale = options["history_scale"]
    if scale is not None:
        if not isinstance(scale, str) or not re.fullmatch(r"0x[0-9a-f]{1,1024}", scale):
            raise ValueError("invalid history scale")
        scale = int(scale, 16)
        minimum = history_scale(program)
        if (not scale or minimum is None or scale % minimum
                or scale.bit_length() * program.horizon > 4096):
            raise ValueError("incompatible history scale")
    return OptimizedProgram.wrap(program, risky, scale)


def _json(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(data):
    return sha256(_json(data).encode("ascii")).hexdigest()


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate IR key {name!r}")
        result[name] = value
    return result


def _fields(value, names):
    if not isinstance(value, dict) or value.keys() != set(names.split()):
        raise ValueError(f"expected IR object with fields {names}")


def _token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[^\s#\x00-\x1f\ud800-\udfff]+", value):
        raise ValueError("expected an IR identifier")
    return value


def _tick(value):
    if type(value) is not int or not 0 <= value <= 1000:
        raise ValueError("IR tick must be an integer in 0..1000")
    return value


def _fraction(text):
    # Accept the two forms emitted by rational_text. Never interpret exponents here.
    if not isinstance(text, str) or not re.fullmatch(r"[0-9]+(?:/[0-9]+)?|0x[0-9a-f]+/0x[0-9a-f]+", text):
        raise ValueError("invalid IR rational")
    return retro.read_rational(text)


def _encode_number(value):
    # Preserve integers supplied by Program callers in the model fingerprint.
    if type(value) is int:
        return value
    return value.hex()


def _number(value, *, guard=False):
    if type(value) is int and value >= 0 and math.isfinite(value):
        return value
    # Inverting an unsatisfiable exit contract produces an infinite entry guard.
    if guard and value == "inf":
        return math.inf
    if isinstance(value, str):
        number = float.fromhex(value)
        if math.isfinite(number) and number >= 0 and number.hex() == value:
            return number
    raise ValueError("invalid nonnegative binary64 IR quantity")


def _quantities(values, pools, *, guard=False):
    if not isinstance(values, dict) or not values.keys() <= pools.keys():
        raise ValueError("invalid IR resource map or undeclared resource")
    return {key: _number(value, guard=guard) for key, value in values.items()}


def _encode_quantities(values):
    return {key: _encode_number(value) for key, value in values.items()}


def _encode_rule(rule):
    risk = None
    if not isinstance(rule.weight, Fraction):
        raise ValueError(f"expected exact weight for {rule.name}")
    if rule.risk is not None:
        chance, target = rule.risk
        if not isinstance(chance, Fraction):
            raise ValueError(f"expected exact risk for {rule.name}")
        risk = dict(probability=retro.rational_text(chance), target=target)
    return dict(name=rule.name, source=rule.source, target=rule.target,
                weight=retro.rational_text(rule.weight), ticks=rule.ticks,
                costs=_encode_quantities(rule.costs), guards=_encode_quantities(rule.guards),
                gains=_encode_quantities(rule.gains), window=list(rule.window),
                risk=risk, handler=rule.handler)


def _rule(row, pools):
    _fields(row, "name source target weight ticks costs guards gains window risk handler")
    name = _token(row["name"])
    target = _token(row["target"])
    ticks = _tick(row["ticks"])
    weight = _fraction(row["weight"])
    window = row["window"]
    if not isinstance(window, list) or len(window) != 2 or _tick(window[0]) > _tick(window[1]):
        raise ValueError(f"invalid IR window for {name}")
    if ticks == 0 or weight <= 0:
        raise ValueError(f"IR duration and weight must be positive for {name}")
    handler = row["handler"]
    if handler is not None and not _token(handler).isidentifier():
        raise ValueError(f"invalid IR handler for {name}")
    risk = row["risk"]
    if risk is not None:
        _fields(risk, "probability target")
        probability = _fraction(risk["probability"])
        alternate = _token(risk["target"])
        if not 0 < probability < 1 or alternate == target:
            raise ValueError(f"invalid IR risk for {name}")
        risk = probability, alternate
    return retro.Rule(name, _token(row["source"]), target, weight,
                      _quantities(row["costs"], pools), ticks=ticks,
                      guards=_quantities(row["guards"], pools, guard=True),
                      gains=_quantities(row["gains"], pools), window=tuple(window),
                      risk=risk, handler=handler)


def _metadata(conversions, diagnostics):
    if not isinstance(diagnostics, list) or not all(isinstance(s, str) for s in diagnostics):
        raise ValueError("invalid IR diagnostics")
    if not isinstance(conversions, dict):
        raise ValueError("invalid IR conversions")
    for key, info in conversions.items():
        _token(key)
        _fields(info, "from to binary64")
        rounded = _number(info["binary64"])
        if (type(info["to"]) is not float or info["to"].hex() != info["binary64"]
                or float(_fraction(info["from"])) != rounded):
            raise ValueError(f"inconsistent IR conversion for {key}")


def _program(doc):
    if not isinstance(doc["levels"], list) or not doc["levels"] or type(doc["by"]) is not bool:
        raise ValueError("invalid IR goal list or horizon mode")
    levels = [_token(goal) for goal in doc["levels"]]
    if not isinstance(doc["pools"], list) or not isinstance(doc["rules"], list):
        raise ValueError("IR pools and rules must be ordered arrays")
    pools = {}
    for row in doc["pools"]:
        _fields(row, "name initial half_life")
        key = _token(row["name"])
        life = _number(row["half_life"])
        if key in pools or life == 0:
            raise ValueError(f"duplicate IR resource or nonpositive half-life for {key}")
        pools[key] = _number(row["initial"]), life
    if not isinstance(doc["reserves"], dict) or not doc["reserves"].keys() <= set(levels):
        raise ValueError("IR reserves must refer to declared goals")
    reserves = {goal: _quantities(values, pools) for goal, values in doc["reserves"].items()}
    if not all(reserves.values()):
        raise ValueError("empty IR reserve")
    incoming = defaultdict(list)
    seen = set()
    for row in doc["rules"]:
        rule = _rule(row, pools)
        if rule.name in seen:
            raise ValueError(f"duplicate IR action {rule.name}")
        seen.add(rule.name)
        incoming[rule.target].append(rule)
    return retro.Program(pools, incoming, _token(doc["start"]), levels, _tick(doc["horizon"]),
                         reserves, doc["by"])


def dumps(program, *, conversions=None, diagnostics=None):
    """Encode resolved planning data without retaining source or include paths."""
    if not isinstance(program, retro.Program):
        raise ValueError("expected a Retro planning program")
    try:
        reports = {} if conversions is None else conversions
        messages = [] if diagnostics is None else diagnostics
        _metadata(reports, messages)
        pools = [dict(name=key, initial=_encode_number(initial), half_life=_encode_number(life))
                 for key, (initial, life) in program.pools.items()]
        rules = []
        for target, group in program.incoming.items():
            for rule in group:
                if rule.target != target:
                    raise ValueError(f"invalid incoming rule index for {rule.name}")
                rules.append(_encode_rule(rule))
        reserves = {g: _encode_quantities(q) for g, q in program.reserves.items()}
        doc = dict(format=FORMAT, schema=schema(program), semantics=retro.SEMANTICS,
                   model_sha256=model_info(program)[1], start=program.start, levels=program.levels,
                   horizon=program.horizon, by=program.by, pools=pools, rules=rules, reserves=reserves,
                   conversions=reports, diagnostics=messages)
        # Program is mutable, so validate callers' edits before writing an artifact.
        plain = _program(doc)
        if isinstance(program, OptimizedProgram):
            scale = history_scale(program)
            doc["optimization"] = dict(source_stochastic=stochastic(program),
                                       history_scale=hex(scale) if scale is not None else None)
            _restore_optimization(plain, doc["optimization"])
        doc["sha256"] = _digest(doc)
        return _json(doc) + "\n"
    except (AttributeError, TypeError, OverflowError, RecursionError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid IR input: {exc}") from exc


def loads(text, *, conversions=None, diagnostics=None):
    """Validate and restore a compiled model. Reports are updated only on success."""
    try:
        doc = json.loads(text, object_pairs_hook=_unique_object)
        if (not isinstance(doc, dict) or doc.get("format") != FORMAT
                or type(doc.get("schema")) is not int or doc["schema"] not in (SCHEMA, OPTIMIZED_SCHEMA)):
            raise ValueError("unsupported Retro IR format or schema")
        fields = ("format schema semantics model_sha256 start levels horizon by "
                  "pools rules reserves conversions diagnostics sha256")
        _fields(doc, fields + (" optimization" if doc["schema"] == OPTIMIZED_SCHEMA else ""))
        if doc["semantics"] != retro.SEMANTICS:
            raise ValueError("incompatible Retro IR semantics")
        checksum = doc.pop("sha256")
        if checksum != _digest(doc):
            raise ValueError("IR checksum mismatch")
        _metadata(doc["conversions"], doc["diagnostics"])
        program = _program(doc)
        if doc["schema"] == OPTIMIZED_SCHEMA:
            program = _restore_optimization(program, doc["optimization"])
        if model_info(program)[1] != doc["model_sha256"]:
            raise ValueError("IR model fingerprint mismatch")
    except (TypeError, OverflowError, RecursionError, ZeroDivisionError) as exc:
        raise ValueError(f"invalid Retro IR: {exc}") from exc
    if conversions is not None:
        conversions.update(doc["conversions"])
    if diagnostics is not None:
        diagnostics.extend(doc["diagnostics"])
    return program
