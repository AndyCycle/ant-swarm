import tempfile
import unittest
from pathlib import Path
from threading import Event

from ant_swarm.orchestration import Exchange, execute_flow, validate_flow
from ant_swarm.studio import DEFAULT, Board, Offline, validate


def node(key, *inputs):
    task = dict(title=key, goal="Set points", items=["field"])
    return dict(id=key, inputs=list(inputs), config=dict(DEFAULT, task=task))


def plan(nodes, mode="auto", budget=36):
    return validate_flow(dict(nodes=nodes, mode=mode, title="test", budget=budget), validate)


class FlowTests(unittest.TestCase):
    def execute(self, cfg, stop=None):
        groups = {n["id"]: {i: Offline() for i in range(1, 4)} for n in cfg["nodes"]}
        with tempfile.TemporaryDirectory() as folder:
            return execute_flow(cfg, Path(folder), groups, Board, stop or Event(), lambda x: None)

    def test_diamond_with_unordered_nodes(self):
        nodes = [node("end", "a:1", "b:1"), node("a", "root:1"), node("b", "root:1"), node("root")]
        for mode in ("inline", "auto", "index"):
            cfg = plan(nodes, mode)
            self.assertEqual(cfg["order"][0], "root")
            self.assertEqual(cfg["order"][-1], "end")
            result = self.execute(cfg)
            self.assertEqual(result["status"], "candidate_delivered")
            self.assertEqual(result["stages"]["end"]["data"], ["points"])
            self.assertEqual(result["stages"]["end"]["reads"], 2 if mode == "index" else 0)
            self.assertEqual(result["calls"], 11 if mode == "index" else 8)

    def test_invalid_graphs(self):
        for nodes in [[node("a", "b:1"), node("b", "a:1")], [node("a"), node("b", "a:2")],
                      [node("a"), node("a")], [node("a"), node("b", "c:1")], [node(".."), node("b")]]:
            with self.assertRaises(ValueError):
                plan(nodes)

    def test_block_only_descendants(self):
        a = node("a")
        a["config"]["budget"] = 1
        result = self.execute(plan([a, node("b", "a:1"), node("c")]))
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["stages"]["a"]["status"], "call_budget_exhausted")
        self.assertEqual(result["stages"]["b"]["status"], "blocked")
        self.assertEqual(result["stages"]["c"]["status"], "candidate_delivered")

    def test_shared_budget_and_stop(self):
        cfg = plan([node("a"), node("b", "a:1")], budget=3)
        result = self.execute(cfg)
        self.assertEqual(result["calls"], 3)
        self.assertEqual(result["status"], "incomplete")
        stop = Event()
        stop.set()
        self.assertEqual(self.execute(cfg, stop)["calls"], 0)

    def test_explicit_inputs_and_paging(self):
        bridge = Exchange({"a:1": ("title", "短"), "a:2": ("data", "A"*8000+"尾")}, "auto")
        self.assertNotIn("尾", bridge.manifest)
        self.assertIn("短", bridge.manifest)
        self.assertEqual(bridge.read("source b:1")["exit"], 1)
        self.assertEqual(bridge.read("source a:2 8000")["output"], "尾")
        self.assertEqual(bridge.read_bytes, 3)
