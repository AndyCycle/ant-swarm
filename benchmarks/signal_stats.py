"""Export non-content metrics, or recompute the paired comparisons without model or Docker."""
import argparse
import csv
import json
from pathlib import Path


def collect(archive):
    from .run_signal_feedback import ARMS, OUTPUT, digest, jobs, suite
    for _, name, case, path, source in jobs(archive):
        panel = "new" if name.startswith("extra-") else "original"
        root = OUTPUT / "feedback" / name
        review = suite.read(root / "review.json")
        scores = suite.read(root / "method-scores.json")
        reference_exit = suite.read(root / "diagnostic.json")["exit"]
        draft = suite.read(path / "colony-summary.json")
        events = (path / "events.jsonl").read_text(encoding="utf8").splitlines()
        usage = [e["usage"] for e in map(json.loads, events) if e["event"] == "model_replied"]
        assert len(usage) == draft["calls"] and digest(source) == review["draft"]
        main_review = review
        arms = ["initial", *ARMS, "gated"]
        if panel == "new":
            arms.append("live")
        for arm in arms:
            actual = suite.read(root / "live.json") if arm == "live" else None
            review = actual["review"] if actual else main_review
            calls = usage.copy()
            seconds = draft["seconds"]
            code, status, size = source, "initial", 0
            if arm != "initial":
                seconds += review["seconds"]
                calls.append(review["usage"])
                status = "no_trigger"
                if arm not in ("gated", "live") or review["trigger"]:
                    key = "evidence" if arm == "gated" else arm
                    repair = actual["repair"] if actual else suite.read(root / (key + ".json"))
                    code, status, size = repair["source"], repair["status"], repair["bytes"]
                    calls.append(repair["usage"])
                    seconds += repair["seconds"]
            grade = scores[digest(code)]
            tests = grade["tests"]
            assert grade["task_id"] == case["task_id"] and tests["tests"] > 0 and not grade["oracle"]
            yield dict(panel=panel, task=case["task_id"], arm=arm, status=status,
                       trigger=int(review["trigger"]), exits="/".join(str(o["exit"]) for o in review["observations"]),
                       reference_exit="" if actual else reference_exit, solved=int(grade["resolved"]),
                       passed=tests["passed"], tests=tests["tests"],
                       calls=len(calls), tokens=sum(c["total_tokens"] for c in calls),
                       inputs=sum(c["prompt_tokens"] for c in calls), seconds=round(seconds, 3), signal_bytes=size)


def summarize(rows):
    report = {}
    for panel in ("original", "new"):
        groups = {}
        for row in rows:
            if row["panel"] == panel:
                by_task = groups.setdefault(row["arm"], {})
                assert row["task"] not in by_task
                by_task[row["task"]] = row
        initial = groups["initial"]
        expected = {"initial", "blank", "note", "evidence", "gated"}
        if panel == "new":
            expected.add("live")
        assert set(groups) == expected
        results = {}
        for arm, tasks in groups.items():
            assert tasks.keys() == initial.keys()
            for task, row in tasks.items():
                assert int(row["calls"]) <= 36 and 0 <= int(row["passed"]) <= int(row["tests"])
                if arm != "live":
                    assert row["trigger"] == initial[task]["trigger"]
                extra = {"initial": 0, "live": 1 + int(row["trigger"]), "gated": 1 + int(row["trigger"])}
                assert int(row["calls"]) == int(initial[task]["calls"]) + extra.get(arm, 2)
                if arm == "gated":
                    other = groups["evidence"] if int(row["trigger"]) else initial
                    assert row["solved"] == other[task]["solved"] and row["passed"] == other[task]["passed"]
            totals = {k: sum(int(r[k]) for r in tasks.values())
                      for k in ("solved", "passed", "tests", "calls", "tokens", "inputs", "signal_bytes")}
            results[arm] = dict(**totals, seconds=round(sum(float(r["seconds"]) for r in tasks.values()), 3),
                                adopted=sum(r["status"] == "adopted" for r in tasks.values()),
                                rejected=sum(r["status"] == "rejected" for r in tasks.values()))
        pairs = {}
        comparisons = [("evidence", "note"), ("evidence", "blank"), ("gated", "evidence"),
                       ("gated", "initial"), ("blank", "initial"), ("note", "initial")]
        if panel == "new":
            comparisons.append(("live", "initial"))
        for a, b in comparisons:
            delta = {k: int(groups[a][k]["solved"]) - int(groups[b][k]["solved"]) for k in initial}
            pairs[a + "_vs_" + b] = {"wins": [k for k in delta if delta[k] > 0],
                                      "losses": [k for k in delta if delta[k] < 0]}
        triggers = [r for r in initial.values() if int(r["trigger"])]
        report[panel] = dict(n=len(initial), triggered=len(triggers),
                             triggered_solved=sum(int(r["solved"]) for r in triggers),
                             triggered_reference_failed=sum(int(r["reference_exit"]) != 0 for r in triggers),
                             reference_failed=sum(int(r["reference_exit"]) != 0 for r in initial.values()),
                             arms=results, paired=pairs)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--archive", type=Path)
    mode.add_argument("--metrics", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.archive:
        records = list(collect(args.archive))
        with (args.out / "cases.csv").open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    else:
        with args.metrics.open(encoding="utf8") as f:
            records = list(csv.DictReader(f))
    (args.out / "summary.json").write_text(json.dumps(summarize(records), indent=2) + "\n", encoding="utf8")
