import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import retro
import retro_run
from retro_runtime import Outcome, audit, execute, manual


ROOT = Path(__file__).resolve().parents[1]


class Sessions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.job = self.folder / "session.json"
        self.model = retro.load_program(ROOT / "retry.retro")

    def test_manual_retry_uses_fresh_id_and_old_report_is_rejected(self):
        first = manual(self.model, self.job)
        self.assertEqual(first, manual(self.model, self.job))
        self.assertEqual(first["next_action"], "send")
        reply = (first["operation_id"], "failure")
        retry = manual(self.model, self.job, report=reply)
        self.assertEqual(retry["next_action"], "send")
        self.assertNotEqual(first["operation_id"], retry["operation_id"])
        before = self.job.read_bytes()
        with self.assertRaisesRegex(ValueError, "stale"):
            manual(self.model, self.job, report=reply)
        with self.assertRaisesRegex(ValueError, "pending"):
            manual(self.model, self.job, observations={"power": 12})
        self.assertEqual(before, self.job.read_bytes())
        result = manual(self.model, self.job, report=(retry["operation_id"], "success"))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(audit(self.model, self.job)["tick"], 2)

    def test_recovery_and_invalid_results(self):
        requests = []

        def fail(request):
            requests.append(request)
            request.balances["power"] = 444
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            execute(self.model, self.job, {"send": fail})
        before = self.job.read_bytes()
        for bad in [None, Outcome(1), Outcome(detail=float("nan")), Outcome(observations={"unknown": 5})]:
            with self.assertRaises(ValueError):
                execute(self.model, self.job, {"send": lambda request: bad})
            self.assertEqual(before, self.job.read_bytes())
        with self.assertRaisesRegex(ValueError, "context"):
            execute(self.model, self.job, {}, context={"id": 112})
        with self.assertRaisesRegex(ValueError, "mode"):
            manual(self.model, self.job)

        def recover(request):
            requests.append(request)
            return Outcome(False, "offline", {"power": 1})

        result = execute(self.model, self.job, {"send": recover})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["last_result"], "offline")
        self.assertEqual(result["tick"], 1)
        self.assertFalse(requests[0].recovering)
        self.assertTrue(requests[1].recovering)
        self.assertEqual(requests[0].operation_id, requests[1].operation_id)
        self.assertEqual(requests[1].balances["power"], 6)
        self.assertEqual(audit(self.model, self.job)["events"], 2)

    def test_binding_scopes_worklists_and_validation(self):
        component = """component test callback
rule inspect entry -> success weight 1
bind inspect %callback
end
start start
want done
horizon 2
use a test start half failed inspect_file
use b test half done failed inspect_file"""
        model = retro.parse(component)
        callback = Mock(return_value=Outcome())
        self.assertEqual(execute(model, self.job, {"inspect_file": callback})["status"], "complete")
        calls = [call.args[0] for call in callback.call_args_list]
        self.assertNotEqual(calls[0].action, calls[1].action)
        self.assertEqual([r.handler for r in calls], ["inspect_file"]*2)
        with self.assertRaises(ValueError):
            execute(retro.parse(component.replace("inspect_file", "other")), self.job, {})
        work = retro.parse("""let tasks = queue a b
worklist $tasks
horizon 2 by
attempt a1 a duration 1 success 1
attempt b1 b duration 1 success 1
bind a1 process
bind b1 process""")
        self.assertEqual(execute(work, self.folder/"queue.json", {"process": callback})["tick"], 2)
        for extra in ["bind a missing", "bind go bad/path", "bind go h\nbind go j"]:
            with self.assertRaises(ValueError):
                retro.parse("start a\nwant b\nhorizon 1\nrule go a -> b weight 1\n" + extra)

    def test_audit_rejects_wrong_probability_or_snapshot(self):
        model = retro.parse("start a\nwant b\nhorizon 1\nrule go a -> b weight 1")
        pending = manual(model, self.job)
        with self.assertRaisesRegex(ValueError, "branch"):
            manual(model, self.job, report=(pending["operation_id"], "failure"))
        manual(model, self.job, report=(pending["operation_id"], "success"))
        record = json.loads(self.job.read_text())
        record["events"][0]["probabilities"]["b"] = "1/2"
        self.job.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "policy"):
            audit(model, self.job)
        record["state"] = "a"
        self.job.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "history"):
            manual(model, self.job)

    def test_impossible_goal_no_side_effects(self):
        model = retro.parse("""start s
want s
horizon 1
resource p 2 half 1
reserve s p=2
rule spend s -> s weight 1 p=1""")
        handler = Mock()
        self.assertEqual(execute(model, self.job, {"spend": handler})["status"], "blocked")
        handler.assert_not_called()

    def test_legacy_backup_checkpoint_with_pending_action(self):
        source = self.folder/"data.txt"
        source.write_text("example")
        args = (source, self.folder/"left", self.folder/"right", self.job)
        retro_run.run(*args, energy=10, steps=1)
        record = json.loads(self.job.read_text())
        record["identity"] = record["identity"]["context"]
        record.pop("schema")
        record["events"][0] = {"tick": 0, "observed_energy": 10.0}
        record["events"][1].pop("operation_id")
        record["events"][1].pop("success")
        record["pending"] = "add_right"
        self.job.write_text(json.dumps(record))
        self.assertEqual(retro_run.run(*args)["status"], "complete")
        self.assertEqual((self.folder/"right"/source.name).read_text(), "example")

    def test_checkpoint_lock_prevents_concurrent_execution(self):
        def run_inside(request):
            with self.assertRaises(OSError):
                execute(self.model, self.job, {})
            return Outcome()
        result = execute(self.model, self.job, {"send": run_inside}, steps=1)
        self.assertEqual(result["tick"], 1)

    def test_first_decision_matches_policy_for_long_horizon(self):
        program = retro.parse("start s\nwant g\nhorizon 101 by\nresource e 3 half 500\n"
                              "wait delay s\nrule send s -> g weight 1 e=1\nwindow send 100 100")
        nodes = []
        score, _ = retro.policy(program, nodes_out=nodes)
        self.assertEqual(retro.policy(program, first_only=True), (score,nodes[0]["action"]))
        with patch.object(retro, "brief", side_effect=AssertionError):
            self.assertEqual(manual(program, self.job)["next_action"], "delay")
