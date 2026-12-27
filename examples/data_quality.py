"""Check one numeric CSV column, with scan coverage chosen by Retro.

    python examples/data_quality.py readings.csv --column temperature --checkpoint audit.json

Use --budget 4 for a cheaper check of the first --sample-size records (default 100).
Use --steps 1 to pause after the header. Reuse the same paths and settings to resume,
optionally supplying the observed remaining credit with --budget. Every invocation
snapshots the source to bind the checkpoint to its contents. Credits model validation
work. Only a full scan can reach clean. Defects report data record numbers starting
at one, excluding the header. Exit codes are 0 for clean or paused, 1 for rejected,
sampled or insufficient credit, and 2 for execution or input errors.
"""
import argparse
import csv
import hashlib
from io import TextIOWrapper
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import retro
from retro_runtime import Outcome, execute


def defect(row, width, index):
    if len(row) != width:
        return "wrong_field_count"
    value = row[index].strip()
    if not value:
        return "missing_value"
    try:
        number = float(value)
    except ValueError:
        return "not_numeric"
    if not math.isfinite(number):
        return "nonfinite"
    return None


def inspect(stream, column, action, sample_size):
    stream.seek(0)
    rows = csv.reader(stream, strict=True)
    checked = invalid = 0
    issues = []
    try:
        header = next(rows, [])
        if not header or not all(name.strip() for name in header) or len(set(header)) != len(header):
            return Outcome(success=False, detail={"error": "invalid_header"})
        if column not in header:
            return Outcome(success=False, detail={"error": "missing_column"})
        if action == "check_header":
            return Outcome(success=True, detail={"fields": len(header)})
        index = header.index(column)
        for row in rows:
            checked += 1
            reason = defect(row, len(header), index)
            if reason:
                invalid += 1
                if len(issues) < 10:
                    issues.append({"record": checked, "reason": reason})
            if action == "sample_scan" and checked == sample_size:
                break
    except (csv.Error, UnicodeDecodeError):
        return Outcome(success=False, detail={"error": "invalid_csv_or_utf8", "checked": checked})
    if not checked:
        return Outcome(success=False, detail={"error": "no_data"})
    return Outcome(success=invalid == 0, detail={
        "scope": "full" if action == "full_scan" else "prefix",
        "checked": checked, "invalid": invalid, "issues": issues,
    })


def audit(source, column, checkpoint, *, sample_size=100, budget=None, steps=None):
    source = Path(source).resolve(strict=True)
    checkpoint = Path(checkpoint).absolute()
    model_path = Path(__file__).with_suffix(".retro")
    if not source.is_file() or not column.strip() or sample_size < 1:
        raise ValueError("expected a source file, a column name and a positive sample size")
    protected = (source, model_path, Path(__file__))
    for path in (checkpoint, checkpoint.with_name(checkpoint.name + ".lock")):
        if any(path.resolve() == p.resolve() or (path.exists() and path.samefile(p)) for p in protected):
            raise ValueError("checkpoint or lock conflicts with an input file")

    program = retro.load_program(model_path)
    digest = hashlib.sha256()
    with TemporaryFile() as snapshot:
        with source.open("rb") as data:
            for block in iter(lambda: data.read(1024 * 1024), b""):
                digest.update(block)
                snapshot.write(block)
        context = dict(source=str(source), sha256=digest.hexdigest(), column=column,
                       sample_size=sample_size, validation_version=1)
        observations = {"credit": budget} if budget is not None else None
        with TextIOWrapper(snapshot, encoding="utf-8-sig", newline="") as stream:
            def check(request):
                return inspect(stream, column, request.action, sample_size)

            handlers = {"check_header": check, "scan": check}
            result = execute(program, checkpoint, handlers, context=context,
                             observations=observations, steps=steps)
    action = result.pop("last_action")
    detail = result.pop("last_result")
    if action is not None:
        result.update(last_check=action, findings=detail)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("source", type=Path)
    cli.add_argument("--column", required=True)
    cli.add_argument("--checkpoint", type=Path, required=True)
    cli.add_argument("--sample-size", type=int, default=100)
    cli.add_argument("--budget", type=float, help="observed current credit")
    cli.add_argument("--steps", type=int)
    args = cli.parse_args()
    try:
        result = audit(**vars(args))
    except (OSError, ValueError, retro.SearchLimit) as exc:
        cli.error(str(exc))
    print(json.dumps(result))
    if result["status"] not in ("complete", "paused"):
        cli.exit(1)


if __name__ == "__main__":
    main()
