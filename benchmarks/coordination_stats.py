"""Recompute paired estimates from the public per-episode CSV, using the standard library."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from random import Random
from statistics import mean, median


CONTRASTS = (
    ("traces", "legacy"), ("traces", "notes"), ("traces", "checks"),
    ("traces", "solo"), ("adaptive", "traces"), ("adaptive", "legacy"), ("adaptive", "solo"),
)
FIELDS = ("resolved", "calls", "terminal_calls", "check_runs", "check_records",
          "same_revision_checks", "handoffs", "renewals", "public_done_tail",
          "cross_requests", "notes_sent", "notes_received", "note_bytes", "board_bytes",
          "prompt_tokens", "completion_tokens", "total_tokens", "cache_hit", "cache_miss",
          "missing_usage", "peak_calls")
METRICS = ("resolved", "total_tokens", "estimated_yuan", "seconds", "board_bytes", "calls")


def aggregate(rows):
    summary = {k: sum(int(r[k]) for r in rows) for k in FIELDS}
    summary.update(episodes=len(rows), cases=len({r["case"] for r in rows}),
                   multi_worker=sum(int(r["active_workers"]) > 1 for r in rows),
                   statuses=dict(Counter(r["status"] for r in rows)),
                   mean_seconds=round(mean(float(r["seconds"]) for r in rows), 4),
                   median_seconds=round(median(float(r["seconds"]) for r in rows), 4),
                   estimated_yuan=round(sum(float(r["estimated_yuan"]) for r in rows), 8),
                   max_calls=max(int(r["calls"]) for r in rows))
    summary["pass_rate"] = summary["resolved"] / len(rows)
    return summary


def sign_flip(deltas):
    """Exact two-sided randomization test. Swap arms jointly for all repeats of one task."""
    counts = Counter({0: 1})
    for change in deltas:
        if change:
            updated = Counter()
            for score, n in counts.items():
                updated[score + change] += n
                updated[score - change] += n
            counts = updated
    observed = abs(sum(deltas))
    return sum(n for v, n in counts.items() if abs(v) >= observed) / sum(counts.values())


def paired(left, right, *, samples=10000):
    a = {(r["case"], r["repeat"]): r for r in left}
    b = {(r["case"], r["repeat"]): r for r in right}
    if a.keys() != b.keys() or len(a) != len(left) or len(b) != len(right):
        raise ValueError("Expected exactly one observation per arm, task and repeat")
    tasks = sorted({name for name, _ in a})
    repeats = sorted({rep for _, rep in a})
    if len(a) != len(tasks) * len(repeats):
        raise ValueError("Incomplete task by repeat grid")
    groups = defaultdict(list)
    for i, name in enumerate(tasks):
        groups[a[name, repeats[0]]["benchmark"]].append(i)
    # Pair before resampling. No repeat of a task is ever sampled independently.
    totals = {k: [sum(float(a[name, rep][k]) - float(b[name, rep][k]) for rep in repeats)
                  for name in tasks] for k in METRICS}
    deltas = [int(x) for x in totals["resolved"]]
    pairs = [int(a[k]["resolved"]) - int(b[k]["resolved"]) for k in a]
    rng = Random(20261214)
    bootstrap = {k: [] for k in METRICS}
    for _ in range(samples):
        pick = [i for group in groups.values() for i in rng.choices(group, k=len(group))]
        for k, values in totals.items():
            bootstrap[k].append(sum(values[i] for i in pick) / len(a))
    estimates = {}
    for k, values in totals.items():
        draws = sorted(bootstrap[k])
        scale = 100 if k == "resolved" else 1
        estimates[k] = {
            "mean_delta": round(scale * sum(values) / len(a), 8),
            "interval95": [round(scale * draws[int((samples - 1) * p)], 8) for p in (.025, .975)],
        }
    return dict(tasks=len(tasks), repeats=len(repeats), pairs=len(pairs), wins=pairs.count(1),
                losses=pairs.count(-1), ties=pairs.count(0), better_tasks=sum(d > 0 for d in deltas),
                worse_tasks=sum(d < 0 for d in deltas), exact_two_sided_p=sign_flip(deltas),
                paired_differences=estimates)


def summarize(rows, *, samples=10000):
    report = {
        "method": ("Each contrast is left minus right, per episode. Resolution differences in percentage points. "
                   "Two-sided exact paired sign flips on task totals. Percentile bootstrap, stratified by "
                   "benchmark, sampling task IDs with all their repeats together. Seed 20261214. "
                   "Secondary contrasts are exploratory, with no multiplicity correction."),
        "bootstrap_samples": samples,
        "panels": {},
    }
    for panel in sorted({r["panel"] for r in rows}):
        subset = [r for r in rows if r["panel"] == panel]
        by_arm = {arm: [r for r in subset if r["arm"] == arm] for arm in sorted({r["arm"] for r in subset})}
        summary = dict(arms={arm: aggregate(values) for arm, values in by_arm.items()}, contrasts={})
        for x, y in CONTRASTS:
            if x in by_arm and y in by_arm:
                summary["contrasts"][x + "-" + y] = paired(by_arm[x], by_arm[y], samples=samples)
        for key in ("benchmark", "repeat"):
            summary[key] = {
                label: {arm: aggregate([r for r in values if r[key] == label]) for arm, values in by_arm.items()}
                for label in sorted({r[key] for r in subset})
            }
        report["panels"][panel] = summary
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metrics", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with args.metrics.open(encoding="utf-8-sig", newline="") as stream:
        result = summarize(list(csv.DictReader(stream)))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
