import json
import tempfile
import unittest
from pathlib import Path

from ant_swarm import Reply, run_colony
from ant_swarm import traces


def reply(name, **arguments):
    return Reply("", tool_calls=[{"id": "call-1", "type": "function", "function":
                                 {"name": name, "arguments": json.dumps(arguments)}}])


class SequenceModel:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.inputs = []
        self.tools = []

    def generate(self, messages, **kwargs):
        self.inputs.append(json.loads(json.dumps(messages)))
        self.tools.append({t["function"]["name"] for t in kwargs["tools"]})
        return next(self.replies)


class ColonyTests(unittest.TestCase):
    def test_record_format_handles_multiline_data_and_pins_active_evidence(self):
        rows = [dict(id=i, worker=1, revision=i, kind="observation",
                     payload=dict(command='printf "A"\nctl', exit=1, output=output))
                for i, output in enumerate(("", "中\r\n|a\n[2,0,1,0]\n\n", "😀" * 900), 1)]
        rows.append(dict(id=4, worker=0, revision=3, kind="public_check",
                         payload=dict(name="x", status="fail", output="one\ntwo")))
        job = dict(signal="terminal-error", evidence=1, revision=3)
        initial = traces.view(rows, job, 2, 20)
        self.assertEqual(traces.decode_records(traces.encode_records(initial)), initial)
        next_view = traces.view(rows, job, 2, 16)
        text = traces.encode_records(next_view, initial)
        header = json.loads(text.partition("\n")[0])
        self.assertEqual(header["keep"], [2, 3])
        self.assertEqual(header["checks"][0]["id"], 4)
        self.assertEqual(traces.decode_records(text, initial), next_view)
        next_view["shared_world"]["evidence"][1]["output"] = "different preview"
        text = traces.encode_records(next_view, initial)
        self.assertEqual(json.loads(text.partition("\n")[0])["keep"], [3])
        self.assertEqual(traces.decode_records(text, initial), next_view)

    def test_only_consecutive_renewal_keeps_a_base_claim(self):
        def collect(fmt):
            model = SequenceModel([reply("terminal", command=str(i)) for i in range(6)] + [reply("finish")])
            with tempfile.TemporaryDirectory() as tmp:
                result = run_colony("Task", model, lambda c: dict(exit=0, output=c * 10),
                                    lambda: [dict(name="test", status="pass")], tmp,
                                    workers=2, quantum=1, coordination="adaptive", evidence_format=fmt)
                self.assertEqual(result["status"], "candidate_delivered")
                return [[m["content"] for m in messages[2:] if m["role"] == "user"] for messages in model.inputs]

        original, compact = collect("json"), collect("records")
        self.assertEqual([len(frames) for frames in compact], [1, 2, 1, 2, 1, 2, 1])
        for current, frames in zip(original, compact):
            base = None
            for text in frames:
                base = traces.decode_records(text, base)
            self.assertEqual(base, json.loads(current[0]))
        self.assertTrue(json.loads(compact[3][-1].partition("\n")[0])["keep"])

    def test_single_worker_has_no_unbounded_renewals(self):
        model = SequenceModel([reply("terminal", command="look")] * 5)
        with tempfile.TemporaryDirectory() as tmp:
            run_colony("Task", model, lambda c: dict(exit=0, output="ok"), lambda: [], tmp, workers=1,
                       max_calls=5, quantum=1, coordination="adaptive", evidence_format="records")
        for messages in model.inputs:
            self.assertEqual(sum(m["role"] == "user" for m in messages[2:]), 1)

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

    def test_traces_expose_only_measured_state_and_keep_private_history(self):
        first = Reply("private plan", tool_calls=reply("terminal", command="read").tool_calls)
        model = SequenceModel([first, reply("terminal", command="write"),
                               reply("publish_evidence", summary="invented", evidence_ids=[1]), reply("finish")])
        with tempfile.TemporaryDirectory() as temporary:
            result = run_colony("Task", model, lambda cmd: {"exit": 0, "output": cmd + " result"},
                                lambda: [], temporary, workers=2, quantum=1, max_calls=4, coordination="traces")
            self.assertEqual(result["status"], "candidate_delivered")
            self.assertEqual(result["calls_by_worker"], {1: 2, 2: 2})
            self.assertNotIn("publish_evidence", model.tools[0])
            self.assertNotIn("private plan", json.dumps(model.inputs[1]))
            self.assertIn("read result", json.dumps(model.inputs[1]))
            self.assertIn("private plan", json.dumps(model.inputs[2]))
            self.assertIn("write result", json.dumps(model.inputs[2]))
            self.assertNotIn("invented", json.dumps(model.inputs[3]))
            self.assertEqual(result["evidence_count"], 2)
            for i, messages in enumerate(model.inputs):
                boards = [json.loads(m["content"]) for m in messages[2:] if m["role"] == "user"]
                self.assertEqual(len(boards), 1)
                self.assertEqual(boards[0]["calls_left"], 4 - i)

    def test_closed_world_ends_work_even_when_the_goal_failed(self):
        for mode in ("legacy", "traces", "adaptive"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                model = SequenceModel([reply("terminal", command="act")])
                result = run_colony("Task", model, lambda cmd: {"exit": 0, "output": "done"},
                                    lambda: [dict(name="world", status="fail", closed=True)],
                                    temporary, quantum=1, coordination=mode)
                self.assertEqual(result["status"], "environment_closed")
                self.assertEqual(result["calls"], 1)
                self.assertEqual(result["handoffs"], 0)
                self.assertEqual(result["final_public_checks"][0]["status"], "fail")

    def test_current_check_can_close_before_worker_tests_or_further_batch_actions(self):
        commands = []
        batch = reply("add_check", command="probe")
        batch.tool_calls.append(reply("terminal", command="extra").tool_calls[0] | {"id": "call-2"})
        model = SequenceModel([batch])
        with tempfile.TemporaryDirectory() as tmp:
            result = run_colony("Task", model, commands.append,
                                lambda: [{"name": "one-shot", "status": "unknown", "closed": True}],
                                tmp, coordination="traces")
        self.assertFalse(commands)
        self.assertEqual(result["status"], "environment_closed")

    def test_packing_protects_current_failure_and_completes_recent_results(self):
        outputs = {"large": "甲" * 2400, "recent": "乙" * 950, "error": "丙" * 1500}
        def claim(packed, counter=None):
            model = SequenceModel([reply("terminal", command=cmd) for cmd in outputs] + [reply("finish")])
            with tempfile.TemporaryDirectory() as tmp:
                run_colony("Task", model, lambda c: {"exit": int(c == "error"), "output": outputs[c]},
                           lambda: [], tmp, quantum=3, coordination="traces", pack_evidence=packed,
                           count_tokens=counter)
                return model.inputs[3][-1]["content"]
        fixed, packed = claim(False), claim(True)
        before, after = [json.loads(s)["shared_world"]["evidence"] for s in (fixed, packed)]
        self.assertLessEqual(len(packed.encode()), len(fixed.encode()))
        self.assertEqual(before[-1], after[-1])
        self.assertTrue(before[1]["truncated"])
        self.assertNotIn("truncated", after[1])
        self.assertEqual(after[1]["output"], outputs["recent"])
        self.assertEqual([r["command"] for r in after], list(outputs))
        # Model that charges more for the newly exposed middle of the second observation.
        guarded = claim(True, lambda text: 1 + int(outputs["recent"] in text))
        self.assertEqual(guarded, fixed)

    def test_failed_delivery_uses_one_checkpoint_and_a_new_worker(self):
        state = {"fixed": False}

        def execute(command):
            state["fixed"] = True
            return {"exit": 0, "output": "fixed"}

        def check():
            return [dict(name="semantics", status="pass" if state["fixed"] else "fail")]

        model = SequenceModel([reply("finish"), reply("terminal", command="fix"), reply("finish")])
        with tempfile.TemporaryDirectory() as temporary:
            result = run_colony("Task", model, execute, check, temporary, max_calls=3, coordination="adaptive")
            self.assertEqual(result["public_check_runs"], 2)
            self.assertEqual(result["calls_by_worker"], {1: 1, 2: 2, 3: 0})
            self.assertEqual(result["handoffs"], 1)
            job = json.loads(model.inputs[1][-1]["content"])
            self.assertEqual(job["claimed_work"]["signal"], "check:semantics")
            self.assertEqual(job["shared_world"]["evidence"][0]["status"], "fail")

    def test_renewal_is_bounded_and_failures_rotate(self):
        commands = ["a", "b", "c", "d", "e", "f", "g", "h", "i"]
        model = SequenceModel([reply("terminal", command=c) for c in commands])
        with tempfile.TemporaryDirectory() as temporary:
            result = run_colony("Task", model, lambda c: {"exit": int(c == "f"), "output": c},
                                lambda: [], temporary, max_calls=9, quantum=2, coordination="adaptive")
            events = [json.loads(line) for line in (Path(temporary) / "events.jsonl").read_text().splitlines()]
            self.assertEqual([e["worker"] for e in events if e["event"] == "model_replied"],
                             [1, 1, 1, 1, 2, 2, 3, 3, 3])
            self.assertEqual(result["handoffs"], 2)
            self.assertEqual(result["status"], "call_budget_exhausted")
            self.assertEqual(result["calls"], 9)
            self.assertIn("terminal-error", model.inputs[6][-1]["content"])
            self.assertNotIn("terminal-error", model.inputs[8][-1]["content"])

    def test_truncated_external_action_is_retrievable_and_retains_error_tail(self):
        output = "prefix" + "x" * 500 + "middle" + "x" * 500 + "tail"
        model = SequenceModel([reply("terminal", command="run"), reply("get_evidence", ids=[1]),
                               reply("terminal", command="continue"), reply("finish")])
        with tempfile.TemporaryDirectory() as temporary:
            run_colony("Task", model, lambda c: {"exit": 1, "output": output}, lambda: [],
                       temporary, quantum=1, workers=2, coordination="traces")
            preview = json.loads(model.inputs[1][-1]["content"])["shared_world"]["evidence"][0]
            self.assertTrue(preview["truncated"])
            self.assertTrue(preview["output"].endswith("tail"))
            self.assertNotIn("middle", preview["output"])
            actual = json.loads(model.inputs[3][-2]["content"])["evidence"][0]
            self.assertEqual(actual["payload"]["output"], output)


if __name__ == "__main__":
    unittest.main()
