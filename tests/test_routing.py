import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from ant_swarm.council import run_council
from ant_swarm.models import Reply
from ant_swarm.orchestration import Exchange, execute_flow, validate_flow
from ant_swarm.routing import Trails, route
from ant_swarm.studio import DEFAULT, Board, Offline, validate


class Script:
    def __init__(self, **answer):
        self.answer = answer
        self.seen = []

    def generate(self, messages, *, tools):
        self.seen.append(json.loads(messages[-1]["content"]))
        fn = tools[0]["function"]["name"]
        return Reply(
            "",
            {"prompt_tokens": 800},
            tool_calls=[{"function": dict(name=fn, arguments=json.dumps(self.answer))}],
        )


def actors(first="abc", second="abc", choice="A"):
    return dict(
        draft=Script(answer=first),
        challenge=Script(answer=second),
        resolve=Script(choice=choice, answer=""),
        followup=Script(choice="B", answer=""),
    )


def check(text):
    return dict(valid=bool(text))


class RoutingTests(unittest.TestCase):
    def test_cost_and_last_slot(self):
        data = {"x": ("topic", "a" * 1000)}
        self.assertFalse(route(data, "dynamic", price=100)["x"]["inline"])
        self.assertTrue(route(data, "dynamic", price=1500)["x"]["inline"])
        self.assertTrue(route(data, "dynamic", price=0, remaining=1)["x"]["inline"])
        self.assertFalse(route(data, "auto", price=1500)["x"]["inline"])

    def test_reinforce_and_decay_without_crossing_scopes(self):
        t = Trails()
        data = {"x": ("topic", "a" * 1000)}

        def inline():
            return route(data, "dynamic", trails=t, scope="left/", price=500)["x"]["inline"]

        self.assertFalse(inline())
        t.observe("left/x", used=True, accepted=True)
        self.assertTrue(inline())
        self.assertEqual(t.probability("right/x"), 0.25)
        for _ in range(4):
            t.observe("left/x", used=True, accepted=False)
        self.assertFalse(inline())
        self.assertNotIn("a" * 1000, str(t.values))

    def test_autonomous_shortcut_and_solo_history(self):
        clients = actors()
        r = run_council("test", clients, check, architecture="solo")
        self.assertEqual(r["calls"], 2)
        self.assertEqual(clients["challenge"].seen[0]["previous"], "abc")
        self.assertEqual(clients["resolve"].seen, [])
        r = run_council("test", actors("", "ok"), check)
        self.assertEqual((r["reason"], r["answer"]), ("only_valid", "ok"))

    def test_one_fetch_and_no_private_history(self):
        clients = actors("x" * 2000, "y", "read")
        result = run_council("test", clients, check, dynamic=False)
        self.assertEqual((result["calls"], result["reads"], result["answer"]), (4, 1, "y"))
        self.assertNotIn("previous", clients["challenge"].seen[0])
        self.assertNotIn("x" * 2000, str(clients["resolve"].seen))
        self.assertIn("x" * 2000, str(clients["followup"].seen))

    def test_flow_order_budget_and_scope(self):
        keys = ["unrelated", "root", "consumer"]
        nodes = [
            dict(
                id=k,
                inputs=["root:1"] if k == "consumer" else [],
                config=dict(DEFAULT, task=dict(title=k, goal="Set points", items=["field"])),
            )
            for k in keys
        ]
        plan = validate_flow(
            dict(title="pilot", nodes=nodes, mode="dynamic", autonomous=True, learn=True, budget=6), validate
        )
        seen, t = [], Trails()
        clients = {k: {1: Offline()} for k in keys}

        def save(r):
            seen.extend(k for k, v in r["stages"].items() if v["status"] == "running")

        with TemporaryDirectory() as d:
            r = execute_flow(plan, Path(d), clients, Board, Event(), save, trails=t)
        self.assertEqual(seen[0], "root")
        self.assertEqual(r["stages"]["root"]["allowance"], 2)
        self.assertEqual((r["calls"], r["status"]), (6, "candidate_delivered"))
        self.assertGreater(t.probability("consumer/root:1"), 0.25)
        self.assertFalse(Exchange({}, "dynamic", trails=t).manifest)
