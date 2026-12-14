import json
import unittest
from unittest.mock import Mock

from ant_swarm.models import Reply
from ant_swarm.trust import (Policy, anchored, check_context, failures, run_trust, second_context,
                             signals, supported, update)

TASK = "Return the sum of all values. Raise ValueError for empty input."
A = dict(normal="assert f([1]) == 1", normal_quote="the sum of all values",
         boundary="assert False", boundary_quote="Raise ValueError for empty input")
B = dict(normal="assert f([2]) == 2", boundary="assert 0")
OK = {"exit": 0, "output": ""}
FAIL = {"exit": 1, "output": "AssertionError: mismatch"}


def observations(a=FAIL, b=FAIL):
    return {"a": dict(normal=a, boundary=OK), "b": dict(normal=b, boundary=OK)}


class TrustTests(unittest.TestCase):
    def test_quote_and_origin(self):
        self.assertTrue(anchored("the sum of\n all values", TASK))
        self.assertFalse(anchored("", TASK))
        self.assertTrue(supported({"exit": 1, "output": 'File "/app/solution.py", line 2, in f\nValueError'}))
        self.assertFalse(supported({"exit": 1, "output": "NameError: missing fixture"}))
        self.assertFalse(supported({"exit": 124, "output": "AssertionError"}))
        wrong = dict(A, normal_quote="Unspecified limit")
        self.assertFalse(failures(Policy(), TASK, wrong, B, observations()))
        self.assertEqual(failures(Policy(trust=False), TASK, wrong, B, observations()), {"normal"})

    def test_corroboration(self):
        self.assertFalse(failures(Policy(), TASK, A, B, observations(b=OK)))
        self.assertEqual(failures(Policy(cross=False), TASK, A, B, observations(b=OK)), {"normal"})
        self.assertFalse(failures(Policy(), TASK, A, dict(B, normal=A["normal"] + "\n# copied"), observations()))

    def test_scope(self):
        history = check_context(TASK, "draft", {"source": "new"}, "new")
        data = second_context(history, A, solo=False)
        self.assertEqual(set(data), {"contract", "requirements"})
        self.assertNotIn("assert", json.dumps(data))
        self.assertIn("first_tests", second_context(history, A, solo=True))

    def test_version_changes_only(self):
        fail, good = observations(), observations(OK, OK)
        for before, now, changed, expected in [(fail, fail, False, 1), (fail, fail, True, 1.5),
                                                (fail, good, True, 0.5), (good, fail, True, 1)]:
            posted, strength = signals(Policy(), TASK, A, B, before, now, changed=changed)
            self.assertEqual(strength["normal"], expected)
            self.assertEqual(bool(posted), expected == 1.5)
        self.assertTrue(signals(Policy(trail=False), TASK, A, B, good, fail, changed=True)[0])
        self.assertEqual(update({"normal": 1.5}, set())["normal"], 0.75)

    def test_budget(self):
        model = Mock()
        result = run_trust(TASK, "draft", model, Mock(), remaining=3)
        self.assertEqual(result["calls"], 0)
        model.generate.assert_not_called()

    def test_optional_stop_without_signal(self):
        model = Mock()
        model.generate.side_effect = [Reply("", {}, tool_calls=[{"function": {
            "name": name, "arguments": json.dumps(args)}}])
            for name, args in [("revise", {"source": "better"}), ("test", A), ("test", B)]]
        result = run_trust(TASK, "draft", model, lambda *_: OK, remaining=4, skip_clear=True)
        self.assertEqual((result["calls"], result["source"], result["status"]), (3, "better", "no_signal"))

    def test_filter_controls(self):
        from benchmarks.trust_stress import stress
        rows = stress()
        self.assertTrue(rows["ungrounded"]["raw"])
        self.assertFalse(rows["ungrounded"]["T"])
        self.assertTrue(rows["persistent_bug"]["TXP"])
        self.assertFalse(rows["different_slot"]["TXP"])
        self.assertFalse(rows["transient"]["P"])
        self.assertFalse(rows["narrow_bug"]["X"])

    def test_reject_regression(self):
        def action(name, args):
            return Reply("", {}, tool_calls=[{"function": {"name": name, "arguments": json.dumps(args)}}])
        model = Mock()
        model.generate.side_effect = [action("revise", {"source": "v1"}), action("test", A),
                                      action("test", B), action("revise", {"source": "v2"})]

        def execute(source, script):
            if script == "pass":
                return OK
            if script in (A["normal"], B["normal"]):
                return FAIL if source != "v2" else OK
            return FAIL if source == "v2" else OK

        result = run_trust(TASK, "draft", model, execute, remaining=4)
        self.assertEqual(result["source"], "v1")
        self.assertEqual(result["calls"], 4)
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(len(result["signals"]), 1)
