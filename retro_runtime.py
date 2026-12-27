"""Run compiled Retro models with application callbacks or externally reported outcomes."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import retro
from retro_proof import model_info
from retro_std.local import LocalPlanner


@dataclass(frozen=True)
class Request:
    action: str
    state: str
    tick: int
    balances: dict
    operation_id: str
    recovering: bool
    handler: str


@dataclass(frozen=True)
class Outcome:
    success: bool = True
    detail: object = None
    observations: dict | None = None


@contextmanager
def exclusive(path):
    with path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def save(path, record):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8") as out:
        temp = Path(out.name)
        try:
            json.dump(record, out, allow_nan=False, indent=2)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _decision(planner, program, state, tick, balances):
    scores, action = planner.decide(state, tick, balances)
    return action, {g: retro.rational_text(p) for g, p in zip(program.levels, scores)}


def replan(program, state, tick, balances):
    """Make a single absolute-time decision from a fresh model snapshot."""
    return _decision(LocalPlanner(program), program, state, tick, balances)


def measurements(program, values):
    if values is None:
        return {}
    if not isinstance(values, dict) or not values.keys() <= program.pools.keys():
        raise ValueError("observations must name declared resource pools")
    return {k: retro.number(str(v)) for k, v in values.items()}


def json_value(value):
    """Normalize JSON values before updating the journal."""
    return json.loads(json.dumps(value, allow_nan=False))


def transition(program, rules, state, tick, balances, action, success):
    rule = rules.get(action)
    if rule is None or rule.source != state or not rule.available(tick, program.horizon):
        raise ValueError("action unavailable at this state or tick")
    after = retro.advance(rule, balances, program.pools)
    if after is None:
        raise ValueError("insufficient resources for action")
    if type(success) is not bool or (not success and not rule.risk):
        raise ValueError("outcome must select a declared branch")
    return rule.target if success else rule.risk[1], tick + rule.ticks, after


def replay(program, rules, record, *, audit=False):
    """Reconstruct the snapshot from events without invoking application handlers."""
    if not isinstance(record["events"], list):
        raise ValueError("expected a list of events")
    state, tick = program.start, 0
    balances = {k: v for k, (v, _) in program.pools.items()}
    seen = set()
    planner = LocalPlanner(program) if audit else None
    for event in record["events"]:
        if event["tick"] != tick:
            raise ValueError("event tick mismatch")
        if "action" not in event:
            balances.update(measurements(program, event["observations"]))
            continue
        if event["state"] != state:
            raise ValueError("event state mismatch")
        operation = event["operation_id"]
        if not isinstance(operation, str) or not operation or operation in seen:
            raise ValueError("invalid or duplicate operation")
        seen.add(operation)
        if audit:
            action, chances = _decision(planner, program, state, tick, balances)
            if action != event["action"] or chances != event["probabilities"]:
                raise ValueError("recorded decision disagrees with the policy")
        state, tick, balances = transition(program, rules, state, tick, balances,
                                            event["action"], event["success"])
        if state != event["destination"] or balances != event["balances"]:
            raise ValueError("event destination or resource balance mismatch")
    snapshot = record["state"], record["tick"], record["balances"]
    if type(record["tick"]) is not int or (state, tick, balances) != snapshot:
        raise ValueError("checkpoint disagrees with its history")
    pending = record["pending"]
    if pending is not None:
        if not isinstance(pending["id"], str) or not pending["id"] or pending["id"] in seen:
            raise ValueError("invalid pending operation")
        transition(program, rules, state, tick, balances, pending["action"], True)
        if audit and pending["action"] != _decision(planner, program, state, tick, balances)[0]:
            raise ValueError("pending action disagrees with the policy")


class _Session:
    """One locked checkpoint. Save intent before dispatch, then commit a complete transition."""

    def __init__(self, planner, path, identity):
        self.planner = planner
        program = self.program = planner._model
        self.migrated = False
        self.path = path
        self.rules = {r.name: r for group in program.incoming.values() for r in group}
        if path.exists():
            try:
                record = json.loads(path.read_text(encoding="utf8"))
                if identity["mode"] == "backup" and "schema" not in record:
                    if record["identity"] != identity["context"]:
                        raise ValueError("source snapshot, model or destination changed")
                    self.upgrade_backup(record, identity)
                if record["schema"] != 1 or record["identity"] != identity:
                    raise ValueError("source snapshot, model, context or execution mode changed")
                replay(program, self.rules, record)
            except (KeyError, TypeError, AttributeError) as exc:
                raise ValueError("invalid session checkpoint") from exc
        else:
            record = dict(schema=1, identity=identity, state=program.start, tick=0,
                          balances={k: v for k, (v, _) in program.pools.items()},
                          events=[], pending=None)
        self.record = record

    def upgrade_backup(self, record, identity):
        for event in record["events"]:
            if "observed_energy" in event:
                event["observations"] = {"energy": event.pop("observed_energy")}
            else:
                rule = self.rules[event["action"]]
                event["success"] = event["destination"] == rule.target
                event["operation_id"] = uuid4().hex
        if record["pending"]:
            record["pending"] = dict(action=record["pending"], id=uuid4().hex)
        record.update(schema=1, identity=identity)
        self.migrated = True

    def observe(self, values):
        observed = measurements(self.program, values)
        if observed:
            if self.record["pending"]:
                raise ValueError("reconcile the pending operation before updating resources")
            self.record["events"].append(dict(tick=self.record["tick"], observations=observed))
            self.record["balances"] = {**self.record["balances"], **observed}

    def decision(self):
        record = self.record
        state, tick = record["state"], record["tick"]
        action, scores = _decision(self.planner, self.program, state, tick, record["balances"])
        pending = record["pending"]
        if pending and pending["action"] != action:
            raise ValueError("pending action disagrees with the plan")
        if not pending and not any(retro.read_rational(p) for p in scores.values()):
            action = None
            status = "blocked"
        elif action is None:
            status = "complete" if state == self.program.levels[0] else "degraded"
        else:
            status = "paused"
        latest = next((e for e in reversed(record["events"]) if "action" in e), {})
        return dict(state=state, tick=tick, balances=record["balances"].copy(), status=status,
                    next_action=action, probabilities=scores,
                    handler=(self.rules[action].handler or action) if action else None,
                    last_action=latest.get("action"), last_result=latest.get("result"))

    def prepare(self, decision):
        pending = self.record["pending"]
        recovering = pending is not None
        if not recovering:
            pending = dict(action=decision["next_action"], id=uuid4().hex)
            self.record["pending"] = pending
            save(self.path, self.record)
        return Request(pending["action"], decision["state"], decision["tick"],
                       decision["balances"].copy(), pending["id"], recovering, decision["handler"])

    def commit(self, operation_id, outcome, decision):
        pending = self.record["pending"]
        if not pending or pending["id"] != operation_id:
            raise ValueError("stale or unknown operation ID")
        if not isinstance(outcome, Outcome):
            raise ValueError("handler must return an Outcome")
        action = pending["action"]
        destination, end, after = transition(self.program, self.rules, decision["state"],
                                              decision["tick"], decision["balances"], action,
                                              outcome.success)
        event = dict(tick=decision["tick"], state=decision["state"], action=action,
                     probabilities=decision["probabilities"], operation_id=operation_id,
                     success=outcome.success, result=json_value(outcome.detail),
                     destination=destination, balances=after)
        self.record["events"].append(event)
        self.record.update(state=destination, tick=end, balances=after, pending=None)
        self.observe(outcome.observations)
        save(self.path, self.record)

    def run(self, handlers, observations, steps):
        if steps is not None and (type(steps) is not int or steps < 0):
            raise ValueError("steps must be a nonnegative integer")
        self.observe(observations)
        if observations or not self.path.exists() or self.migrated:
            save(self.path, self.record)
        count = 0
        while True:
            decision = self.decision()
            action = decision["next_action"]
            if action is None or count == steps:
                return decision
            handler = handlers.get(decision["handler"])
            if not callable(handler):
                raise ValueError(f"missing handler {decision['handler']!r} for action {action!r}")
            request = self.prepare(decision)
            outcome = handler(request)
            self.commit(request.operation_id, outcome, decision)
            count += 1


@contextmanager
def _session(program, checkpoint, mode, context):
    if not isinstance(program, retro.Program):
        raise ValueError("a planning model is required")
    path = Path(checkpoint).absolute()
    lock = path.with_name(path.name + ".lock")
    if path.is_symlink() or lock.is_symlink():
        raise ValueError("checkpoint and lock must be regular local files")
    planner = LocalPlanner(program)
    identity = dict(mode=mode, semantics=retro.SEMANTICS, model=model_info(planner._model)[1],
                    context=json_value(context))
    with exclusive(lock):
        yield _Session(planner, path, identity)


def execute(program, checkpoint, handlers, *, context=None, observations=None, steps=None):
    """Execute at most steps actions. Handlers must reconcile retries by operation ID."""
    with _session(program, checkpoint, "callbacks", context) as session:
        return session.run(handlers, observations, steps)


def manual(program, checkpoint, *, report=None, observations=None):
    """Return one pending action or commit a reported outcome and issue the next action."""
    with _session(program, checkpoint, "manual", None) as session:
        if report is not None:
            operation_id, outcome = report
            if outcome not in ("success", "failure"):
                raise ValueError("expected success or failure")
            session.commit(operation_id, Outcome(outcome == "success", observations=observations),
                           session.decision())
        else:
            session.observe(observations)
        decision = session.decision()
        if decision["next_action"]:
            request = session.prepare(decision)
            decision.update(operation_id=request.operation_id, status="pending")
            rule = session.rules[request.action]
            decision["success"] = rule.target
            if rule.risk:
                decision["failure"] = rule.risk[1]
        else:
            save(session.path, session.record)
        return decision


def audit(program, checkpoint):
    """Check recorded decisions and transitions. Never dispatch actions."""
    if not isinstance(program, retro.Program):
        raise ValueError("a planning model is required")
    record = json.loads(Path(checkpoint).read_text(encoding="utf8"))
    identity = record["identity"]
    if (record["schema"] != 1 or identity["semantics"] != retro.SEMANTICS
            or identity["model"] != model_info(program)[1]):
        raise ValueError("checkpoint model mismatch")
    rules = {r.name: r for group in program.incoming.values() for r in group}
    replay(program, rules, record, audit=True)
    return dict(status="verified", events=len(record["events"]), state=record["state"],
                tick=record["tick"], pending=record["pending"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("model", type=Path)
    cli.add_argument("--checkpoint", required=True, type=Path)
    cli.add_argument("--observe", nargs="+", metavar="POOL=VALUE")
    cli.add_argument("--report", nargs=2, metavar=("OPERATION_ID", "OUTCOME"))
    cli.add_argument("--audit", action="store_true")
    args = cli.parse_args()
    try:
        program = retro.load_program(args.model)
        if not isinstance(program, retro.Program):
            raise ValueError("expected a planning model")
        if args.audit:
            if args.report or args.observe:
                cli.error("--audit requires a read-only query")
            result = audit(program, args.checkpoint)
        else:
            observations = retro.quantities(args.observe or [], program.pools)
            result = manual(program, args.checkpoint, report=args.report, observations=observations)
        print(json.dumps(result))
        if result["status"] in ("degraded", "blocked"):
            cli.exit(1)
    except (OSError, KeyError, ValueError, TypeError, AttributeError, retro.SearchLimit) as exc:
        cli.exit(2, f"session error: {exc}\n")


if __name__ == "__main__":
    main()
