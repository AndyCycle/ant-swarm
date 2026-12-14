from contextlib import closing
import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
from threading import Barrier

from ant_swarm import Signal, Task, read_events, run
from ant_swarm.leaderboard import FakeModel, leaderboard_task
from ant_swarm.world import World
from benchmarks.dependency_signals import Builder, STRATEGIES, benchmark, instance, measure, synthetic
from examples.field_dependencies import CopyField, field_task


class DependencyTests(unittest.TestCase):
    def test_independent_jobs_can_all_start_before_the_first_returns(self):
        barrier = Barrier(3, timeout=10)

        class ConcurrentBuilder(Builder):
            def generate(self, messages):
                barrier.wait()
                return super().generate(messages)

        task, _ = instance(synthetic("independent", 3, 0), 0, "cold")
        with tempfile.TemporaryDirectory() as tmp:
            report = run(task, ConcurrentBuilder(), Path(tmp) / "parallel",
                         strategy="ready", workers=3, max_calls=3)
        self.assertEqual((report["status"], report["rounds"], report["calls"]), ("passed", 1, 3))

    def test_published_partial_chain_matches_the_current_runner(self):
        scenario = "0-chain-18-partial"
        path = Path(__file__).resolve().parents[1] / "docs/evaluation/dependencies/cases.csv"
        with path.open(encoding="utf-8", newline="") as stream:
            published = [r for r in csv.DictReader(stream) if r["case"] == scenario]
        with tempfile.TemporaryDirectory() as tmp:
            rows = benchmark(Path(tmp) / "rerun", STRATEGIES, case=scenario)
        self.assertEqual([{k: str(v) for k, v in r.items()} for r in rows], published)

    def test_version_watch_avoids_two_obsolete_field_updates(self):
        with tempfile.TemporaryDirectory() as root:
            direct, watched = [run(field_task(flag), CopyField(), Path(root) / str(flag), strategy="ready")
                               for flag in (False, True)]
        for report in (direct, watched):
            self.assertEqual((report["status"], report["rounds"], report["stale"]), ("passed", 3, 0))
        self.assertEqual((direct["calls"], direct["rewrites"]), (6, 2))
        self.assertEqual((watched["calls"], watched["rewrites"]), (4, 0))
        self.assertLess(watched["input_bytes"], direct["input_bytes"])

    def test_watch_protects_commit_without_sending_contents(self):
        task = Task({"root": {"large": "metadata"}, "input": {"field": "score"}, "view": {}},
                    ("view",), lambda state: [Signal("view", "Refresh", reads=("input",), watches=("root",))])
        with closing(sqlite3.connect(":memory:")) as db:
            world = World(db, task)
            job = world.claim(1, world.ready_targets(), 1)
            self.assertEqual(set(job.contents), {"input", "view"})
            self.assertEqual(set(job.versions), {"input", "view", "root"})
            world.migrate({"root": {"large": "changed metadata"}}, 1)
            self.assertEqual(world.finish(job, 1, {"field": "score"}, None), "stale")

    def test_watch_blocks_a_descendant_through_a_currently_valid_input(self):
        task = Task({"a": {}, "b": {}, "c": {}}, ("a", "b", "c"),
                    lambda state: [Signal("a", "Update"), Signal("c", "Update", ("b",), watches=("a",))])
        with closing(sqlite3.connect(":memory:")) as db:
            self.assertEqual(World(db, task).ready_targets(), frozenset(["a"]))

    def test_waits_for_inputs_even_when_the_consumer_sorts_first(self):
        graph = {"input": dict(source="a", inputs=[]), "output": dict(source="b", inputs=["input"])}
        task, expected = instance(graph, 0, "cold")
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "build"
            result = measure(directory, task, expected, "ready")
            self.assertEqual((result["passed"], result["calls"], result["stale"]), (1, 2, 0))
            claimed = list(read_events(directory / "world.sqlite3", "claimed"))
            self.assertEqual([len(event["versions"]) for event in claimed], [1, 2])
            self.assertEqual([event["round"] for event in claimed], [1, 2])

    def test_shared_inputs_allow_parallel_consumers(self):
        task, expected = instance(synthetic("diamond", 5, 0), 0, "cold")
        with tempfile.TemporaryDirectory() as root:
            result = measure(Path(root) / "join", task, expected, "ready")
        self.assertEqual((result["passed"], result["calls"], result["rounds"]), (1, 5, 3))
        self.assertEqual(result["conflicts"], 0)

    def test_cycle_allows_one_member_and_rechecks_before_more_work(self):
        graph = {"a": ["b"], "b": ["c"], "c": ["b"]}
        items = {k: dict(source=k, inputs=v, build="") for k, v in graph.items()}

        def check(contents):
            return [Signal(k, "Fill an empty digest", tuple(deps))
                    for k, deps in graph.items() if not contents[k]["build"]]

        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / "cycle"
            result = run(Task(items, tuple(items), check), Builder(), directory, strategy="ready")
            events = list(read_events(directory / "world.sqlite3", "ready"))
        self.assertEqual(events[0]["targets"], ["b"])
        self.assertEqual(events[1]["targets"], ["a", "c"])
        self.assertEqual(result["status"], "passed")

    def test_external_changes_still_reject_old_snapshots(self):
        with tempfile.TemporaryDirectory() as root:
            result = run(leaderboard_task(), FakeModel(), Path(root) / "demo", strategy="ready")
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["stale"], 1)
