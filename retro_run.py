"""Execute a two-directory local backup with observed outcomes and durable checkpoints."""
import argparse
import hashlib
from importlib.resources import files
import json
import os
from pathlib import Path
import shutil
import tempfile

import retro
from retro_runtime import Outcome, _session, replan

SIDES = {"first_left": 0, "add_left": 0, "first_right": 1, "add_right": 1}


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def publish(source, target, expected):
    """Publish only verified bytes. A completed publication is safe to replay."""
    if target.is_symlink():
        raise ValueError(f"destination is a symbolic link: {target}")
    if target.exists():
        if not target.is_file() or digest(target) != expected:
            raise ValueError(f"destination conflicts with snapshot: {target}")
        return "reused"
    out = tempfile.NamedTemporaryFile(dir=target.parent, delete=False, prefix=".retro-")
    temporary = Path(out.name)
    try:
        with out, source.open("rb") as inp:
            shutil.copyfileobj(inp, out, 1024 * 1024)
            out.flush()
            os.fsync(out.fileno())
        if digest(temporary) != expected:
            raise ValueError("copied bytes differ from source snapshot")
        if os.name == "nt":
            temporary.rename(target)
        else:
            os.link(temporary, target)
        return "copied"
    finally:
        temporary.unlink(missing_ok=True)


def run(source, left, right, checkpoint, *, energy=None, steps=None):
    source = Path(source).resolve(strict=True)
    checkpoint = Path(checkpoint).absolute()
    targets = [Path(folder).resolve() / source.name for folder in (left,right)]
    lock = checkpoint.with_name(checkpoint.name + ".lock")
    if not source.is_file() or checkpoint.is_symlink() or lock.is_symlink():
        raise ValueError("expected a regular source and local checkpoint")
    paths = [source, *targets, checkpoint, lock]
    if len({p.resolve() for p in paths}) != len(paths):
        raise ValueError("source, destinations and checkpoint paths must be distinct")
    text = files("retro_std").joinpath("live_backup.retro").read_text(encoding="utf8")
    model = retro.parse(text)
    snapshot = digest(source)
    identity = dict(source=str(source), sha256=snapshot, targets=list(map(str, targets)),
                    semantics=retro.SEMANTICS, model=hashlib.sha256(text.encode()).hexdigest())

    def replicate(request):
        target = targets[SIDES[request.action]]
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            return Outcome(True, publish(source, target, snapshot))
        except OSError as exc:
            return Outcome(False, str(exc))

    with _session(model, checkpoint, "backup", identity) as session:
        for side, target in zip(("left", "right"), targets):
            if session.record["state"] in (side, "both"):
                if target.is_symlink() or not target.is_file() or digest(target) != snapshot:
                    raise ValueError(f"verified replica missing or changed: {target}")
        observations = {"energy": energy} if energy is not None else None
        return session.run(dict.fromkeys(SIDES, replicate), observations, steps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("left",type=Path)
    parser.add_argument("right",type=Path)
    parser.add_argument("--checkpoint",type=Path,required=True)
    parser.add_argument("--energy",help="observed current energy, including on resume")
    parser.add_argument("--steps",type=int,help="pause after this many additional attempts")
    args = parser.parse_args()
    try:
        result = run(**vars(args))
        print(json.dumps(result))
        if result["status"] in ("blocked","degraded"):
            parser.exit(1)
    except (OSError, ValueError, KeyError, TypeError, retro.SearchLimit) as exc:
        parser.exit(2,f"backup error: {exc}\n")


if __name__ == "__main__":
    main()
