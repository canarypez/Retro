"""Checked compilation and time-only reachability for Retro planning models."""
import os
from pathlib import Path
import tempfile

import retro
from retro_proof import model_info
from . import cache, ir, optimizer


def _timing(program, cache_dir):
    """Reuse time-only reachability across edits to costs, handlers and probabilities."""
    if cache_dir is None:
        return optimizer.reachability(program), None
    edges = sorted((r.name, r.source, r.target, r.risk[1] if r.risk else None, r.ticks, r.window)
                   for group in program.incoming.values() for r in group)
    key = cache.cache_key("timing", [program.start, program.horizon, program.by, program.levels, edges])
    saved = cache.read_entry(cache_dir, "timing", key)
    if saved:
        arrivals, enabled = saved.get("arrivals"), saved.get("enabled")
        if (isinstance(arrivals, dict) and arrivals.keys() == set(program.levels)
                and all(type(bits) is int and 0 <= bits < 1 << (program.horizon + 1)
                        for bits in arrivals.values())
                and isinstance(enabled, list) and all(isinstance(name, str) for name in enabled)
                and len(enabled) == len(set(enabled)) and set(enabled) <= {edge[0] for edge in edges}):
            # Reattach the current rules, including their declaration order and metadata.
            return (*optimizer.structure(program), arrivals, set(enabled)), True
    timing = optimizer.reachability(program)
    _, _, arrivals, enabled = timing
    cache.write_entry(cache_dir, "timing", key,
                      dict(arrivals={g: arrivals.get(g, 0) for g in program.levels},
                           enabled=sorted(enabled)))
    return timing, False


def inspect_plan(program, *, timing=None):
    rules, states, arrivals, enabled = optimizer.reachability(program) if timing is None else timing
    warnings = []
    earliest = {}
    for goal in program.levels:
        possible = arrivals[goal]
        if not program.by:
            possible &= 1 << program.horizon
        if not possible:
            warnings.append(f"goal {goal!r} has no path satisfying the deadline and action windows")
        earliest[goal] = (possible & -possible).bit_length() - 1 if possible else None
    for rule in rules:
        if rule.name not in enabled:
            warnings.append(f"action {rule.name!r} has no reachable start tick")
    return dict(states=len(states), actions=len(rules), resources=list(program.pools),
                handlers=sorted({r.handler or r.name for r in rules}), earliest_ticks=earliest,
                model_sha256=model_info(program)[1]), warnings


def publish(path, data):
    """Make a complete file visible without replacing an existing plan."""
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(data.encode("utf8"))
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "nt":
            temporary.rename(path)
        else:
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _inspect(model, types, diagnostics, optimize, cache_dir=None):
    """Keep the cached report independent of the requested output filename."""
    report = dict(warnings=list(diagnostics), **types)
    if isinstance(model, retro.Values):
        if types.get("components"):
            report.update(kind="library", summary=f"Checked {len(types['components'])} component templates")
        else:
            report.update(kind="expressions", summary=f"Checked {len(types['values'])} value bindings")
        return None, report, None
    timing, timing_hit = _timing(model, cache_dir)
    if optimize:
        original = model
        model, changes = optimizer.optimize(original, timing=timing)
        changes["folded_expressions"] = report.pop("folded_expressions", 0)
        changes["verification"] = optimizer.verify(original, model)
        report["optimization"] = changes
        # Removing rules that cannot start leaves every arrival tick intact.
        _, _, arrivals, enabled = timing
        timing = (*optimizer.structure(model), arrivals, enabled)
    info, warnings = inspect_plan(model, timing=timing)
    report.update(info, kind="plan", schema=ir.schema(model))
    report["warnings"].extend(warnings)
    report["summary"] = f"Checked {info['states']} states and {info['actions']} actions"
    return model, report, timing_hit


def _restore(entry):
    """Validate the stored IR before publishing it or exposing its metadata."""
    conversions, diagnostics = {}, []
    try:
        report, data = entry["report"], entry["plan"]
        if not isinstance(report["warnings"], list) or not isinstance(report["summary"], str):
            return None
        if report["kind"] == "plan" and isinstance(data, str):
            model = ir.loads(data, conversions=conversions, diagnostics=diagnostics)
            if (report["schema"] != ir.schema(model)
                    or report["actions"] != sum(map(len, model.incoming.values()))
                    or report["resources"] != list(model.pools)):
                return None
        elif report["kind"] in ("expressions", "library") and data is None:
            model = None
            diagnostics.extend(report["warnings"])
        else:
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return model, report, data, conversions, diagnostics


def _checked(source, optimize, cache_dir):
    types, conversions, diagnostics = {}, {}, []
    options = dict(conversions=conversions, diagnostics=diagnostics)
    if cache_dir is None:
        model = retro.load_program(source, **options, type_info=types, fold=optimize)
        model, report, _ = _inspect(model, types, diagnostics, optimize)
        return model, report, None, conversions, diagnostics

    # Parse the same snapshot we hashed, even if an include changes on disk meanwhile.
    compiled = source.suffix.lower() == ".rir"
    dependencies = set()
    if compiled:
        dependencies.add(str(source.resolve()))
        snapshot = source.read_text(encoding="utf-8-sig")
    else:
        snapshot = list(retro.source_rows(source, dependencies=dependencies))
    key = cache.cache_key("build", [compiled, optimize, sorted(dependencies), snapshot])
    entry = cache.read_entry(cache_dir, "build", key)
    restored = _restore(entry) if entry is not None else None
    timing_hit = None
    if restored is not None:
        model, report, data, conversions, diagnostics = restored
    else:
        if compiled:
            model = ir.loads(snapshot, **options)
        else:
            model = retro.parse_rows(snapshot, **options, type_info=types, fold=optimize)
        model, report, timing_hit = _inspect(model, types, diagnostics, optimize, cache_dir)
        data = ir.dumps(model, **options) if model is not None else None
        cache.write_entry(cache_dir, "build", key, dict(report=report, plan=data))
    report["cache"] = dict(key=key, hit=restored is not None, dependencies=len(dependencies),
                           timing_hit=timing_hit)
    return model, report, data, conversions, diagnostics


def build(source, output=None, conversions=None, diagnostics=None, *, optimize=False, cache_dir=None):
    """Check a source file or IR and optionally publish a checked plan."""
    if output is not None:
        output = Path(output)
        if output.suffix.lower() != ".rir":
            raise ValueError("use a .rir extension for the compiled plan")
        if output.exists() or output.is_symlink():
            raise ValueError(f"output already exists: {output}")
    model, report, data, rounded, messages = _checked(Path(source), optimize, cache_dir)
    # A caller may accumulate metadata across builds. Keep it out of shared entries.
    conversions = {} if conversions is None else conversions
    diagnostics = [] if diagnostics is None else diagnostics
    if conversions or diagnostics:
        report["warnings"] = list(diagnostics) + report["warnings"]
        data = None
    conversions.update(rounded)
    diagnostics.extend(messages)
    report["query"] = "compile" if output else "check"
    if output:
        if model is None:
            raise ValueError("compilation requires a planning model; use --eval for expression outputs")
        if data is None:
            data = ir.dumps(model, conversions=conversions, diagnostics=diagnostics)
        publish(output, data)
        report.update(output=str(output), summary=f"Compiled {report['actions']} actions to {output}")
    return report


def verify_build(source, artifact):
    """Compare the unoptimized source plan to an on-disk build without a policy search."""
    if Path(artifact).suffix.lower() != ".rir":
        raise ValueError("verification requires a .rir file")
    original = retro.load_program(source, type_info={})
    if not isinstance(original, retro.Program):
        raise ValueError("verification requires a planning model")
    result = optimizer.verify(original, retro.load_program(artifact))
    return dict(query="verify-optimization", warnings=[], **result,
                summary=f"Verified {result['state_tick_pairs']} reachable state/tick pairs")
