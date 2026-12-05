import json
import tempfile
import unittest
from pathlib import Path

from ant_swarm import Reply, run_colony


def reply(name, **arguments):
    return Reply("", tool_calls=[{"id": "call-1", "type": "function", "function":
                                 {"name": name, "arguments": json.dumps(arguments)}}])


class SequenceModel:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.inputs = []

    def generate(self, messages, **kwargs):
        self.inputs.append(json.loads(json.dumps(messages)))
        return next(self.replies)


class ColonyTests(unittest.TestCase):
    def test_resume_preserves_spent_budget_and_does_not_repeat_terminal(self):
        commands = []

        def execute(command):
            commands.append(command)
            return {"exit": 0, "output": "saved-observation"}

        first = SequenceModel([reply("terminal", command="inspect")])
        second = SequenceModel([reply("finish", summary="continued")])
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            saved = run_colony("Task", first, execute, lambda: [], directory, workers=1, max_calls=1, quantum=1)
            resume = dict(histories={1: first.inputs[0]}, custom_checks={}, worker=1, job=None,
                          segment_remaining=1, summary=saved)
            result = run_colony("Task", second, execute, lambda: [], directory, workers=1,
                                max_calls=2, quantum=1, resume=resume)
            self.assertEqual(result["calls"], 2)
            self.assertEqual(result["calls_by_worker"], {1: 2})
            self.assertEqual(commands, ["inspect"])
            self.assertEqual(result["evidence_count"], 1)

    def test_missing_tool_argument_gets_feedback_without_resetting_budget(self):
        model = SequenceModel([reply("get_evidence"), reply("finish", summary="candidate")])
        with tempfile.TemporaryDirectory() as temporary:
            result = run_colony("Task", model, lambda c: {"exit": 0, "output": ""},
                                lambda: [], Path(temporary), max_calls=2)
            self.assertEqual(result["calls"], 2)
            self.assertIn("Missing required arguments: ids", json.dumps(model.inputs[1]))
            self.assertEqual(result["status"], "candidate_delivered")

    def test_all_workers_share_one_budget_and_observations(self):
        model = SequenceModel([reply("terminal", command="observe")] * 36)
        with tempfile.TemporaryDirectory() as temporary:
            result = run_colony("Task", model, lambda c: {"exit": 0, "output": "observed-proof"},
                                lambda: [], Path(temporary), workers=3, quantum=4)
            self.assertEqual(result["calls"], 36)
            self.assertEqual(sum(result["calls_by_worker"].values()), 36)
            self.assertEqual(result["calls_by_worker"], {1: 12, 2: 12, 3: 12})
            self.assertIn("observed-proof", json.dumps(model.inputs[4]))
            board = json.loads(model.inputs[4][-1]["content"])["shared_world"]
            self.assertEqual(board["evidence"][0]["worker"], 1)
            self.assertGreater(result["handoffs"], 0)

    def test_public_failure_is_handed_to_another_worker_before_delivery(self):
        repaired = False

        def execute(command):
            nonlocal repaired
            repaired = True
            return {"exit": 0, "output": "fixed-file"}

        def check():
            return [dict(name="syntax", status="pass" if repaired else "fail", output="syntax-contract")]

        model = SequenceModel([reply("finish", summary="ready"), reply("terminal", command="fix"),
                               reply("finish", summary="verified")])
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            result = run_colony("Task", model, execute, check, directory, quantum=1)
            self.assertEqual(result["status"], "candidate_delivered")
            self.assertEqual(result["calls"], 3)
            events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
            self.assertEqual([e["accepted"] for e in events if e["event"] == "delivery_requested"], [False, True])
            self.assertIn("check:syntax", json.dumps(model.inputs[1]))
            self.assertEqual(result["calls_by_worker"], {1: 1, 2: 1, 3: 1})

    def test_one_worker_uses_same_checks_and_budget(self):
        model = SequenceModel([reply("terminal", command="read"), reply("finish", summary="candidate")])
        with tempfile.TemporaryDirectory() as temporary:
            result = run_colony("Task", model, lambda c: {"exit": 0, "output": "read"},
                                lambda: [dict(name="limited", status="unknown")], Path(temporary), workers=1)
            self.assertEqual(result["status"], "candidate_delivered")
            self.assertEqual(result["calls_by_worker"], {1: 2})
            self.assertEqual(result["handoffs"], 0)
            self.assertEqual(result["final_public_checks"][0]["status"], "unknown")

    def test_delivery_cannot_precede_mutation_in_same_tool_batch(self):
        batch = reply("finish", summary="premature")
        batch.tool_calls.append(reply("terminal", command="fix").tool_calls[0] | {"id": "call-2"})
        model = SequenceModel([batch])
        with tempfile.TemporaryDirectory() as temporary:
            result = run_colony("Task", model, lambda c: {"exit": 0, "output": "changed"},
                                lambda: [], Path(temporary), max_calls=1)
            self.assertEqual(result["status"], "call_budget_exhausted")


if __name__ == "__main__":
    unittest.main()
