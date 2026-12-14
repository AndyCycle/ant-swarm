from contextlib import closing
import json
import sqlite3
import unittest

from ant_swarm import Signal, Task
from ant_swarm.world import World


class DemandTests(unittest.TestCase):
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
