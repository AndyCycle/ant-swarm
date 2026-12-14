import json
import tempfile
import unittest
from copy import deepcopy

from ant_swarm import Reply, run_colony
from ant_swarm.colony import TRACE_TOOLS
from benchmarks.coordination_models import Channel, frames
from benchmarks.coordination_stats import FIELDS, paired, progress_summary
from benchmarks.run_coordination import ARMS, plan


class ControlModel:
    def __init__(self, arm):
        self.channel = Channel(arm, 2)
        self.boards = []
        self.tools = []
        self.prompts = []

    def generate(self, messages, *, tools, **kwargs):
        prompt, schemas = self.channel.prepare(messages, tools)
        self.tools.append({t["function"]["name"]: t["function"]["parameters"] for t in schemas})
        self.boards.append(json.loads(frames(prompt)[-1]["content"]))
        self.prompts.append(prompt[-1]["content"])
        step = len(self.boards)
        name, args = ("terminal", {"command": f"action-{step}"}) if step <= 2 else ("finish", {})
        if step == 2 and self.channel.arm == "notes":
            args["handoff_note"] = "unverified report"
        return self.channel.receive(Reply("", tool_calls=[{
            "id": f"step-{step}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }]))


class ExperimentalControls(unittest.TestCase):
    def test_partial_second_round_preserves_first_round_and_excludes_unmatched_scores(self):
        rows = [dict(dict.fromkeys(FIELDS, 0), panel="holdout", repeat=rep, case=name, arm=arm,
                     benchmark="fixture", seconds=1, active_workers=1, status="candidate_delivered",
                     estimated_yuan=.01, initial_wave=0)
                for rep in (1, 2) for name in ("a", "b") for arm in ARMS
                if (rep, name, arm) != (2, "b", "notes")]
        result = progress_summary(rows, samples=10)
        self.assertEqual(result["coverage"]["scored"], 23)
        self.assertEqual(result["coverage"]["paired_episodes"], 18)
        self.assertEqual(result["coverage"]["incomplete"][0]["case"], "b")
        for panel, n, reps in (("holdout_1", 2, 1), ("holdout_2", 1, 1), ("holdout", 1, 2)):
            comparison = result["panels"][panel]["contrasts"]["traces-legacy"]
            self.assertEqual((comparison["tasks"], comparison["repeats"]), (n, reps))
        with self.assertRaises(ValueError):
            progress_summary(rows + rows[:1], samples=10)

    def test_a_note_costs_no_extra_turn_and_cannot_modify_other_arms(self):
        before = deepcopy(TRACE_TOOLS)
        models = {}
        for arm in ["notes", "traces", "checks"]:
            with tempfile.TemporaryDirectory() as out:
                model = models[arm] = ControlModel(arm)
                report = run_colony("Task", model, lambda c: {"exit": 0, "output": "observed"},
                                    lambda: [{"name": "public", "status": "pass"}], out,
                                    coordination="traces", quantum=2)
                self.assertEqual(report["calls_by_worker"], {1: 2, 2: 1, 3: 0})
                self.assertIn("public", json.dumps(model.boards[-1]))
        self.assertEqual(TRACE_TOOLS, before)
        self.assertNotIn("handoff_note", models["notes"].tools[0]["terminal"]["required"])
        self.assertIn("handoff_note", models["notes"].tools[1]["terminal"]["required"])
        self.assertIn("handoff_note", models["notes"].prompts[1])
        self.assertNotIn("handoff_note", models["traces"].prompts[1])
        note = models["notes"].boards[-1].pop("handoff_note")
        self.assertEqual(note, "unverified report")
        self.assertEqual(models["notes"].boards[-1], models["traces"].boards[-1])
        self.assertIn("observed", json.dumps(models["traces"].boards[-1]))
        self.assertNotIn("observed", json.dumps(models["checks"].boards[-1]))
        self.assertNotIn("get_evidence", models["checks"].tools[-1])

    def test_counterbalanced_order_and_reverse_replication(self):
        cases = {f"case-{i}": {"benchmark": "offline"} for i in range(12)}
        sequences = []
        for rep in (1, 2):
            order = {n: [] for n in cases}
            for wave in plan(cases, rep):
                self.assertCountEqual([a for a, _ in wave], ARMS)
                self.assertEqual(len({n for _, n in wave}), len(ARMS))
                for arm, name in wave:
                    order[name].append(arm)
            for sequence in order.values():
                self.assertCountEqual(sequence, ARMS)
            sequences.append(order)
        for name in cases:
            self.assertEqual(sequences[0][name], sequences[1][name][::-1])

    def test_repeated_scores_count_as_one_task_in_the_paired_test(self):
        rows = [dict(case=str(task), repeat=repeat, benchmark="fixture", resolved=1,
                     total_tokens=10, board_bytes=4, seconds=1, estimated_yuan=.01, calls=1)
                for task in range(5) for repeat in (1, 2)]
        comparison = paired(rows, [dict(r, resolved=0) for r in rows], samples=100)
        self.assertEqual(comparison["wins"], 10)
        self.assertEqual(comparison["better_tasks"], 5)
        self.assertEqual(comparison["exact_two_sided_p"], 2 / 2**5)
        with self.assertRaises(ValueError):
            paired(rows, rows[:-1])
