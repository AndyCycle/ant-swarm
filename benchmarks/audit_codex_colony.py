"""Export only paired metrics for the adaptive model substitution, or recompute the summary."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .coordination_stats import sign_flip


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def csv_rows(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def export(root, protocol, baseline, out, *, short=False):
    config = read(root / "sol-protocol.json")
    assert sha256(protocol.read_bytes()).hexdigest() == config["reference_protocol"]
    cases = read(protocol)["cases"]
    ds = {r["case"]: r for r in csv_rows(baseline) if
          r["panel"] == "holdout" and r["repeat"] == "1" and r["arm"] == "adaptive"}
    assert set(ds) == set(cases)
    expected = {n for n in cases if not short or cases[n]["benchmark"] == "bigcodebench-hard"}
    assert expected == set(config["case_order"]) and config["quantum"] == (1 if short else 4)
    rows = []
    for name in config["case_order"]:
        folder = root / "codex-sol-adaptive" / name
        meta = cases[name]
        grade = read(folder / "grade.json")
        env = read(folder / "environment.json")
        assert all(grade[k] == meta[k] for k in ("benchmark", "task_id"))
        assert all(env.get(k) == meta[k] for k in ("image_id", "backend_image_id"))
        report = read(folder / "episode.json")
        assert report["requested_model"] == config["model"] and report["coordination"] == "adaptive"
        assert report["workers"] == 3 and 0 < report["calls"] <= config["max_calls"] == 36
        events = [json.loads(line) for line in (folder / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        replies = [e for e in events if e["event"] == "model_replied"]
        assert len(replies) + int(report["status"] == "model_error") == report["calls"]
        with closing(sqlite3.connect((folder / "colony.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT calls FROM state").fetchone()[0] == report["calls"]
        usage = Counter()
        for reply in replies:
            usage.update(reply["usage"])
        workers = [r["worker"] for r in replies]
        assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
        candidate = dict(resolved=int(grade["resolved"]), status=report["status"], calls=report["calls"],
                         active_workers=len(set(workers)), seconds=report["seconds"],
                         handoffs=sum(a != b for a, b in zip(workers, workers[1:])),
                         terminal_calls=report["terminal_calls"], cache_hit=usage["prompt_cache_hit_tokens"],
                         prompt_tokens=usage["prompt_tokens"], completion_tokens=usage["completion_tokens"],
                         total_tokens=usage["total_tokens"], missing_usage=report["calls"] - len(replies))
        row = dict(case=name, benchmark=meta["benchmark"], sol_reasoning_tokens=usage["reasoning_tokens"],
                   ds_estimated_yuan=ds[name]["estimated_yuan"])
        for key, val in candidate.items():
            row["sol_" + key] = val
            row["ds_" + key] = ds[name][key]
        rows.append(row)
    stem = "short" if short else "models"
    with (out / (stem + ".csv")).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    filename = "short-protocol.json" if short else "sol-protocol.json"
    (out / filename).write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return rows


def compare(rows):
    delta = [int(r["sol_resolved"]) - int(r["ds_resolved"]) for r in rows]
    result = dict(cases=len(rows), wins=delta.count(1), losses=delta.count(-1), ties=delta.count(0),
                  exact_two_sided_p=sign_flip(delta))
    for tag in ("sol", "ds"):
        totals = {k: sum(int(r[tag + "_" + k]) for r in rows)
                  for k in ("resolved", "calls", "total_tokens", "handoffs", "terminal_calls",
                            "prompt_tokens", "completion_tokens", "cache_hit", "missing_usage")}
        totals["mean_seconds"] = round(sum(float(r[tag + "_seconds"]) for r in rows) / len(rows), 4)
        totals["multi_worker"] = sum(int(r[tag + "_active_workers"]) > 1 for r in rows)
        result[tag] = totals
    result["ds"]["estimated_yuan"] = round(sum(float(r["ds_estimated_yuan"]) for r in rows), 8)
    return result


def summarize(rows):
    assert len({r["case"] for r in rows}) == len(rows)
    groups = {"all": compare(rows)}
    for domain in sorted({r["benchmark"] for r in rows}):
        groups[domain] = compare([r for r in rows if r["benchmark"] == domain])
    return groups


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--metrics", type=Path)
    source.add_argument("--root", type=Path)
    parser.add_argument("--protocol", type=Path)
    parser.add_argument("--short", action="store_true", help="Audit the separate one-step code arm")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    public = Path(__file__).resolve().parents[1] / "docs/evaluation/coordination/resumed"
    data = csv_rows(args.metrics) if args.metrics else export(
        args.root, args.protocol, public / "case-metrics.csv", args.out, short=args.short)
    report = summarize(data)
    filename = "short.json" if args.short else "models.json"
    (args.out / filename).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(report["all"])
