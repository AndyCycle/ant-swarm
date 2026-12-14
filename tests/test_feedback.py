import json
import unittest
from unittest.mock import Mock

from ant_swarm.feedback import inspect_candidate, revise_candidate, run_feedback
from ant_swarm.models import ModelError, Reply


def action(name, **fields):
    return Reply("", {"total_tokens": 10}, tool_calls=[
        {"function": {"name": name, "arguments": json.dumps(fields)}}])


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.model = Mock()
        self.model.generate.side_effect = [action("publish_probe", probe="assert x", note="text"),
                                           action("replace_solution", source="new")]

    def run_case(self, *codes, remaining=2):
        execute = Mock(side_effect=[{"exit": c, "output": "obs"} for c in codes])
        result = run_feedback("task", "old", self.model, execute, remaining=remaining)
        self.assertEqual(result["calls"], self.model.generate.call_count)
        self.assertEqual(execute.call_count, len(codes))
        return result

    def test_budget(self):
        self.assertEqual(self.run_case(remaining=1)["status"], "budget")

    def test_no_trigger(self):
        self.assertEqual(self.run_case(0, 0)["status"], "no_trigger")

    def test_unstable(self):
        self.assertEqual(self.run_case(1, 0)["source"], "old")

    def test_rollback(self):
        r = self.run_case(1, 1, 1)
        self.assertEqual((r["status"], r["source"]), ("rejected", "old"))

    def test_adoption_without_note(self):
        r = self.run_case(1, 1, 0)
        self.assertEqual((r["status"], r["source"]), ("adopted", "new"))
        self.assertNotIn("note", r["review"])
        spec = self.model.generate.call_args_list[0].kwargs["tools"][0]["function"]["parameters"]
        self.assertEqual(spec["required"], ["probe"])

    def test_blind_branches(self):
        observation = {"exit": 1, "output": "trace"}
        review = inspect_candidate("task", "old", self.model, lambda *_: observation, include_note=True)
        for arm, expected in [("blank", {}), ("note", {"note": "text"}),
                              ("evidence", {"probe": "assert x", "observation": observation})]:
            model = Mock()
            model.generate.return_value = action("replace_solution", source="")
            check = Mock()
            r = revise_candidate("task", "old", review, model, check, arm=arm)
            sent = json.loads(model.generate.call_args.args[0][1]["content"])
            self.assertEqual(sent, {"task": "task", "source": "old", "feedback": expected})
            self.assertEqual(r["source"], "old")
            check.assert_not_called()

    def test_empty_probe(self):
        self.model.generate.side_effect = [action("publish_probe", probe=" ")]
        with self.assertRaisesRegex(ModelError, "empty_probe"):
            self.run_case()
