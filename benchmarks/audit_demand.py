"""Audit the paired dispatch runs and publish metrics without raw worker payloads."""

import argparse
from collections import Counter, defaultdict
import csv
from graphlib import TopologicalSorter
import json
from pathlib import Path

from ant_swarm import read_events
from .audit_dependencies import inspect
from .dependency_signals import IMPORTS, graphs, instance, module_graphs


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def verify_demand(directory, task):
    graph = {k: item["inputs"] for k, item in task.artifacts.items()}
    ancestors = {}
    for name in TopologicalSorter(graph).static_order():
        ancestors[name] = set(graph[name]).union(*(ancestors[i] for i in graph[name]))
    competitions = calls = 0
    for event in read_events(directory / "world.sqlite3"):
        if event["event"] == "checked":
            pending = set(event["signals"])
        elif event["event"] == "model_requested":
            calls += 1
        elif event["event"] == "demand":
            ready = {t for t in pending if ancestors[t].isdisjoint(pending)}
            votes = {i: sum(i in ancestors[t] for t in pending) for i in ready}
            assert event["waiting"] == votes
            assert event["selected"] == sorted(ready, key=lambda x: (-votes[x], x))[:min(3, 36 - calls)]
            competitions += 1
    return competitions


def audit(root, original_controls, out):
    controls = {r["case"]: r for r in read(original_controls) if r["strategy"] == "watch"}
    records, reports = [], {}
    for panel, size, seeds in (("additional", 160, range(6, 10)), ("original", 240, range(6))):
        data = read(root / panel / "cases.csv")
        indexed = {(r["case"], r["strategy"]): r for r in data}
        assert len(indexed) == len(data) == size * 2
        counts = Counter()
        for seed in seeds:
            selection = module_graphs(IMPORTS.with_name("additional-imports.json")) if panel == "additional" else graphs(seed)
            for source, kind, graph in selection:
                for change in ("cold", "partial"):
                    name = f"{seed}-{kind}-{len(graph)}-{change}"
                    task, expected = instance(graph, seed, change)
                    final = {}
                    for arm in ("watch", "demand"):
                        row = indexed.pop((name, arm))
                        assert row["graph"] == kind and row["source"] == source and row["change"] == change
                        directory = root / panel / name / arm
                        _, final[arm] = inspect(directory, row, task, expected)
                        if arm == "watch" and panel == "original":
                            assert row == controls[name]
                            counts["original_controls_reproduced"] += 1
                        if arm == "demand":
                            n = verify_demand(directory, task)
                            counts["demand_decisions"] += n
                            counts["cases_with_competition"] += n > 0
                        counts["audited_runs"] += 1
                        counts["calls"] += int(row["calls"])
                        records.append(dict(panel=panel, **row))
                    counts["matching_finals"] += final["watch"] == final["demand"]
                    counts["cases"] += 1
            print(panel, counts["cases"], "audited cases", flush=True)
        assert not indexed and counts["cases"] == size
        reports[panel] = counts
    with (out / "demand.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)
    (out / "demand-audit.json").write_text(json.dumps(reports, indent=2) + "\n", encoding="utf-8")
    return records


def summarize(rows):
    pairs = defaultdict(dict)
    totals = defaultdict(lambda: defaultdict(Counter))
    for r in rows:
        pair = pairs[r["panel"], r["case"]]
        assert r["strategy"] not in pair
        pair[r["strategy"]] = r
    for (panel, _), pair in pairs.items():
        left, right = pair["watch"], pair["demand"]
        delta = int(right["rounds"]) - int(left["rounds"])
        for group in ("all", left["graph"], left["change"]):
            c = totals[panel][group]
            c["cases"] += 1
            c["fewer"] += delta < 0
            c["same"] += delta == 0
            c["more"] += delta > 0
            for field in ("passed", "calls", "input_bytes", "rounds"):
                c["watch_" + field] += int(left[field])
                c["demand_" + field] += int(right[field])
                c["matched_" + field] += left[field] == right[field]
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--root", type=Path, help="Directory containing original/ and additional/ raw runs")
    source.add_argument("--metrics", type=Path, help="Recompute the paired summary using only the published CSV")
    parser.add_argument("--controls", type=Path, default=IMPORTS.with_name("cases.csv"))
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rows = read(args.metrics) if args.metrics else audit(args.root, args.controls, args.out)
    report = summarize(rows)
    print({p: dict(v["all"]) for p, v in report.items()})
    (args.out / "demand-summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
