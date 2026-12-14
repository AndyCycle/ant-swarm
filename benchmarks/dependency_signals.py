"""Measure scheduling on deterministic artifact builds, without model API calls."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from dataclasses import replace
from graphlib import TopologicalSorter
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from ant_swarm import Reply, Signal, Task, read_events, run

IMPORTS = Path(__file__).resolve().parents[1] / "docs/evaluation/dependencies/imports.json"
STRATEGIES = ("fixed", "signals", "ready", "all_inputs", "watch")


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def synthetic(kind, size, seed):
    graph = {}
    for i in range(size):
        if kind == "independent" or i == 0:
            inputs = []
        elif kind == "chain":
            inputs = [i - 1]
        elif kind == "diamond":
            inputs = list(range(1, i)) if i == size - 1 else [0]
        elif kind == "layers":
            start = (i // 3 - 1) * 3
            inputs = [] if start < 0 else [start + i % 3, start + (i + 1) % 3]
        elif kind == "irregular":
            degree = 1 + int(digest(f"degree-{seed}-{i}")[:4], 16) % 3
            inputs = sorted(range(i), key=lambda j: digest(f"edge-{seed}-{i}-{j}"))[:degree]
        else:
            raise ValueError(kind)
        graph[str(i)] = dict(inputs=list(map(str, inputs)), source=digest(f"source-{i}"))
    return graph


def graphs(seed):
    for kind in ("independent", "chain", "diamond", "layers", "irregular"):
        for size in (9, 18, 27):
            yield "generated", kind, synthetic(kind, size, seed)
    yield from module_graphs(IMPORTS)


def module_graphs(path):
    source = json.loads(path.read_text(encoding="utf-8"))
    modules = source["modules"]
    for entry in source["entries"]:
        members = {entry}
        todo = [entry]
        while todo:
            for module in modules[todo.pop()]["inputs"]:
                if module not in members:
                    members.add(module)
                    todo.append(module)
        yield "imports", entry, {name: modules[name] for name in sorted(members)}


def reference(artifacts):
    """Compute the complete build in dependency order, ignoring all cached outputs."""
    expected = {}
    graph = {name: a["inputs"] for name, a in artifacts.items()}
    for name in TopologicalSorter(graph).static_order():
        token = sha256(artifacts[name]["source"].encode())
        for dep in graph[name]:
            token.update(expected[dep]["build"].encode())
        expected[name] = dict(artifacts[name], build=token.hexdigest())
    return expected


def from_snapshot(item, artifacts):
    return digest(item["source"] + "".join(artifacts[dep]["build"] for dep in item["inputs"]))


def signals(artifacts):
    return [Signal(name, "Rebuild SHA-256 from the source hash and ordered input hashes.", tuple(item["inputs"]))
            for name, item in artifacts.items() if item["build"] != from_snapshot(item, artifacts)]


class Builder:
    """Stateless worker. Its sole input is the runner's snapshot for this claim."""

    def generate(self, messages):
        job = json.loads(messages[-1]["content"])
        contents = job["artifacts"]
        item = contents[job["target"]]
        updated = dict(item, build=from_snapshot(item, contents))
        size = sum(len(m["content"].encode()) for m in messages)
        return Reply(json.dumps({"content": updated}), model="local-builder", usage={"input_bytes": size})


def instance(graph, seed, change):
    # Rename independently of dependency order to avoid favoring alphabetical claim order.
    order = sorted(graph, key=lambda key: digest(f"label-{seed}-{key}"))
    names = {key: f"m{i:02d}" for i, key in enumerate(order)}
    data = {names[key]: dict(source=graph[key]["source"], build="0" * 64,
                             inputs=[names[x] for x in graph[key]["inputs"]]) for key in order}
    if change == "partial":
        data = reference(data)
        changed = sorted(graph, key=lambda key: digest(f"change-{seed}-{key}"))[:(len(data) + 3) // 4]
        for key in changed:
            item = data[names[key]]
            item["source"] = digest("changed-" + item["source"])
    return Task(data, tuple(sorted(data)), signals), reference(data)

def with_ancestors(task, *, send_contents):
    """Compare full reads with version-only observations on the same static graph."""
    graph = {name: a["inputs"] for name, a in task.artifacts.items()}
    upstream = {}
    for name in TopologicalSorter(graph).static_order():
        upstream[name] = set(graph[name]).union(*(upstream[dep] for dep in graph[name]))

    def check(artifacts):
        result = []
        for signal in task.check(artifacts):
            extra = tuple(sorted(upstream[signal.target].difference(signal.reads)))
            if send_contents:
                result.append(replace(signal, reads=signal.reads + extra))
            else:
                result.append(replace(signal, watches=extra))
        return result

    return replace(task, check=check)


def measure(directory, task, expected, strategy):
    scheduling = strategy
    if strategy in ("all_inputs", "watch", "demand"):
        task = with_ancestors(task, send_contents=strategy == "all_inputs")
        scheduling = "demand" if strategy == "demand" else "ready"
    summary = run(task, Builder(), directory, strategy=scheduling, workers=3, max_calls=36)
    database = directory / "world.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        actual = {k: json.loads(v) for k, v in db.execute("SELECT name, content FROM artifacts")}
        rewrites = sum(max(0, v - 2) for (v,) in db.execute("SELECT version FROM artifacts"))
    claims = defaultdict(set)
    for event in read_events(database, "claimed"):
        claims[event["round"]].add(event["target"])
    conflicts = sum(len(set(expected[target]["inputs"]) & group) for group in claims.values() for target in group)
    assert (actual == expected) == (summary["status"] == "passed")
    assert rewrites == summary["rewrites"] and summary["input_bytes"] == summary["usage"]["input_bytes"]
    assert sum(map(len, claims.values())) == summary["calls"] <= 36
    assert summary["calls"] == summary["commits"] + summary["stale"]
    assert max(map(len, claims.values())) <= 3
    return dict(strategy=strategy, passed=int(actual == expected), calls=summary["calls"],
                rounds=summary["rounds"], stale=summary["stale"], rewrites=rewrites,
                conflicts=conflicts, input_bytes=summary["usage"]["input_bytes"])


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["case"]].append(row)
    strategies = list(dict.fromkeys(r["strategy"] for r in rows))

    def totals(items):
        by_arm = {key: Counter() for key in strategies}
        for item in items:
            target = by_arm[item["strategy"]]
            target["cases"] += 1
            for k in ("passed", "calls", "rounds", "stale", "rewrites", "conflicts", "input_bytes", "required"):
                target[k] += int(item[k])
        return by_arm

    for group in groups.values():
        assert sorted(r["strategy"] for r in group) == sorted(strategies)
    paired = [r for group in groups.values() if all(int(r["passed"]) for r in group) for r in group]
    report = {}
    for source in ("all", "generated", "imports"):
        cases = [r for r in rows if source == "all" or r["source"] == source]
        common = [r for r in paired if source == "all" or r["source"] == source]
        report[source] = dict(attempted=totals(cases), common_pass=totals(common))
    for field in ("change", "graph", "size"):
        report[field] = {key: totals(r for r in rows if str(r[field]) == key)
                         for key in sorted({str(r[field]) for r in rows})}
    return report


def benchmark(out, strategies, case=None, *, additional=False):
    out.mkdir(parents=True)
    rows = []
    with (out / "cases.csv").open("w", encoding="utf-8", newline="") as stream:
        for seed in (range(6, 10) if additional else range(6)):
            selected = module_graphs(IMPORTS.with_name("additional-imports.json")) if additional else graphs(seed)
            for source, kind, graph in selected:
                for change in ("cold", "partial"):
                    name = f"{seed}-{kind}-{len(graph)}-{change}"
                    if case and case != name:
                        continue
                    task, expected = instance(graph, seed, change)
                    for strategy in strategies:
                        result = measure(out / name / strategy, task, expected, strategy)
                        row = dict(case=name, source=source, graph=kind, size=len(graph), seed=seed, change=change,
                                   required=sum(expected[k] != task.artifacts[k] for k in expected), **result)
                        if not rows:
                            writer = csv.DictWriter(stream, fieldnames=list(row), lineterminator="\n")
                            writer.writeheader()
                        writer.writerow(row)
                        rows.append(row)
                    if case:
                        return rows
                if not case:
                    stream.flush()
                    print("Completed", len(rows), "runs", seed, kind, len(graph), flush=True)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--metrics", type=Path, help="Only recompute the summary from an existing CSV")
    parser.add_argument("--strategies", nargs="+", choices=(*STRATEGIES, "demand"), default=STRATEGIES)
    parser.add_argument("--additional", action="store_true", help="Use the 20 additional module graphs and seeds 6 to 9")
    parser.add_argument("--case", help="Run a single scenario, e.g. 0-chain-18-partial")
    args = parser.parse_args()
    if args.metrics:
        with args.metrics.open(encoding="utf-8", newline="") as stream:
            cases = list(csv.DictReader(stream))
        args.out.mkdir(parents=True, exist_ok=True)
    else:
        cases = benchmark(args.out, args.strategies, args.case, additional=args.additional)
        if not cases:
            parser.error(f"No scenario named {args.case}")
    stats = summarize(cases)
    print(json.dumps(stats["all"], indent=2))
    (args.out / "summary.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
