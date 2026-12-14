"""Reconcile independent scores and every dispatch with the two frozen experiment runs."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from graphlib import TopologicalSorter
import json
from pathlib import Path
import sqlite3

from ant_swarm import read_events
from .dependency_signals import STRATEGIES, graphs, instance, summarize


def inspect(directory, row, task, expected):
    database = directory / "world.sqlite3"
    versions = dict.fromkeys(task.artifacts, 1)
    schedule, claims = [], {}
    totals = Counter()
    batches = defaultdict(set)
    for event in read_events(database):
        kind = event["event"]
        if kind == "claimed":
            name = event["target"]
            inputs = event["versions"]
            assert all(versions[k] == v for k, v in inputs.items())
            assert name not in claims
            claims[name] = inputs
            batches[event["round"]].add(name)
            schedule.append((event["round"], event["worker"], name, inputs))
        elif kind == "model_replied":
            totals["input_bytes"] += event["usage"]["input_bytes"]
            totals["calls"] += 1
        elif kind in ("committed", "stale"):
            target = event["target"]
            changed = any(versions[k] != v for k, v in claims.pop(target).items())
            assert changed == (kind == "stale")
            if changed:
                totals["stale"] += 1
            else:
                totals["rewrites"] += versions[target] > 1
                versions[target] += 1
                assert event["version"] == versions[target]
    assert not claims and len(schedule) == totals["calls"] <= 36
    assert max(map(len, batches.values())) <= 3
    totals["rounds"] = len(batches)
    totals["conflicts"] = sum(len(set(expected[name]["inputs"]) & group)
                              for group in batches.values() for name in group)
    totals["required"] = sum(item != task.artifacts[k] for k, item in expected.items())
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        actual = {}
        for name, version, content in db.execute("SELECT name, version, content FROM artifacts"):
            assert version == versions[name]
            actual[name] = json.loads(content)
    totals["passed"] = int(actual == expected)
    for key in ("passed", "calls", "rounds", "stale", "rewrites", "input_bytes", "conflicts", "required"):
        assert totals[key] == int(row[key]), (row["case"], row["strategy"], key)
    return schedule, actual


def chain_rows(directory, strategy, task, expected, actual):
    order = list(TopologicalSorter({k: a["inputs"] for k, a in expected.items()}).static_order())
    initial = {s.target for s in task.check(task.artifacts)}
    actions = [e for e in read_events(directory / "world.sqlite3") if e["event"] in ("committed", "stale")]
    last = {e["target"]: e["seq"] for e in actions if e["event"] == "committed"}
    for action in actions:
        target = action["target"]
        if action["event"] == "stale":
            result = "stale"
        elif action["seq"] != last[target]:
            result = "overwritten"
        else:
            result = "correct" if actual[target] == expected[target] else "unfinished"
        yield dict(strategy=strategy, position=order.index(target) + 1, target=target,
                   changed=int(target in initial), round=action["round"], worker=action["worker"], result=result)


def audit(base, extension, out):
    index = {}
    for root in (base, extension):
        with (root / "cases.csv").open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                key = row["case"], row["strategy"]
                assert key not in index
                index[key] = (root / key[0] / key[1], row)
    rows, chain, report = [], [], Counter()
    for seed in range(6):
        for source, kind, graph in graphs(seed):
            for change in ("cold", "partial"):
                case = f"{seed}-{kind}-{len(graph)}-{change}"
                task, expected = instance(graph, seed, change)
                outputs = {}
                for strategy in STRATEGIES:
                    directory, row = index.pop((case, strategy))
                    assert row["source"] == source and row["change"] == change and row["graph"] == kind
                    assert int(row["seed"]) == seed and int(row["size"]) == len(graph)
                    outputs[strategy] = inspect(directory, row, task, expected)
                    if case == "0-chain-18-partial":
                        chain.extend(chain_rows(directory, strategy, task, expected, outputs[strategy][1]))
                    rows.append(row)
                    report["runs"] += 1
                    report["worker_requests"] += int(row["calls"])
                first, second = outputs["all_inputs"], outputs["watch"]
                report["matching_schedules"] += first[0] == second[0]
                report["matching_artifacts"] += first[1] == second[1]
                report["cases"] += 1
        print("Audited", report["runs"], "runs", flush=True)
    assert not index and report["cases"] == 240
    out.mkdir(parents=True, exist_ok=True)
    for key, records in (("cases", rows), ("chain", chain)):
        with (out / f"{key}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    for name, data in (("summary", summarize(rows)), ("audit", report)):
        (out / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(dict(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--extension", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    audit(args.base, args.extension, args.out)
