from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ant_swarm import Signal, Task
from ant_swarm.world import World
from benchmarks.dependency_signals import digest, measure, reference, signals


class DemandTests(unittest.TestCase):
    def test_a_large_fanout_can_delay_a_longer_serial_chain(self):
        # Five shared leaves each vote for b, c and d. Four tasks wait for a0,
        # yet that five-stage chain sets the lower bound on total rounds.
        graph = {f"a{i}": [f"a{i - 1}"] if i else [] for i in range(5)}
        graph.update({k: [] for k in ("b", "c", "d")})
        graph.update({f"leaf{i}": ["b", "c", "d"] for i in range(5)})
        data = {k: dict(inputs=deps, source=digest(k), build="0" * 64) for k, deps in graph.items()}
        task = Task(data, tuple(data), signals)
        with tempfile.TemporaryDirectory() as tmp:
            results = [measure(Path(tmp) / name, task, reference(data), name) for name in ("watch", "demand")]
        self.assertEqual([r["passed"] for r in results], [1, 1])
        self.assertEqual([r["calls"] for r in results], [13, 13])
        self.assertEqual([r["rounds"] for r in results], [5, 6])

    def test_a_waiting_target_votes_once_and_votes_expire(self):
        def check(items):
            pending = [Signal("a", "fix"), Signal("b", "fix"), Signal("z", "fix")]
            if not items["consumer"]:
                pending.append(Signal("consumer", "fix", reads=("z",), watches=("z",)))
            return pending

        items = {k: {} for k in ("a", "b", "z", "consumer")}
        with closing(sqlite3.connect(":memory:")) as db:
            world = World(db, Task(items, tuple(items), check))
            self.assertEqual(world.ready_targets(demand_slots=2), {"a", "z"})
            details = db.execute("SELECT details FROM events WHERE event='demand'").fetchone()[0]
            self.assertEqual(json.loads(details)["waiting"], {"a": 0, "b": 0, "z": 1})
            world.migrate({"consumer": {"done": True}}, 1)
            self.assertEqual(world.ready_targets(demand_slots=2), {"a", "b"})

    def test_high_demand_does_not_make_a_blocked_target_eligible(self):
        items = {k: {} for k in ("a", "b", "upstream", "x", "y")}
        signals = [Signal("a", "fix"), Signal("b", "fix", reads=("upstream",)), Signal("upstream", "fix"),
                   Signal("x", "fix", reads=("b",)), Signal("y", "fix", reads=("b",))]
        with closing(sqlite3.connect(":memory:")) as db:
            world = World(db, Task(items, tuple(items), lambda _: signals))
            self.assertEqual(world.ready_targets(demand_slots=1), {"upstream"})
