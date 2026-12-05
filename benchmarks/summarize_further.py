"""Measured new trials, paired controls and explicitly sourced composite coverage."""

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .further_suite import OUTPUT, ROOT, cases
from .usable_agents import write_json

OLD = ROOT / "runs/expanded-eval-20261202"
ARMS = ("ant-signals", "loopx-matched", "mini-swe-native", "aider", "codex-multi")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def usage(logs):
    counts = Counter()
    cost = seconds = 0.0
    peak_requests = 0
    for row in logs:
        values = {k: v for k, v in (row["usage"] or {}).items() if isinstance(v, int)}
        if row["usage"] is not None:
            assert all(k in values for k in ("prompt_tokens", "completion_tokens", "total_tokens",
                                             "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")), row
            assert values["prompt_cache_hit_tokens"] + values["prompt_cache_miss_tokens"] == values["prompt_tokens"]
        counts.update(values)
        moment = datetime.fromisoformat(row.get("requested_at_utc", row["utc"])).astimezone(timezone(timedelta(hours=8)))
        peak = row["peak"] if "peak" in row else moment.weekday() < 5 and (9 <= moment.hour < 12 or 14 <= moment.hour < 18)
        peak_requests += bool(peak)
        cost += ((values.get("prompt_cache_hit_tokens", 0) * .02 + values.get("prompt_cache_miss_tokens", 0)
                 + values.get("completion_tokens", 0) * 4) * (2 if peak else 1) / 1e6)
        seconds += row["seconds"]
    assert counts["prompt_tokens"] + counts["completion_tokens"] == counts["total_tokens"]
    return {"requests": len(logs), "errors": sum(r["status"] != 200 for r in logs), "usage": dict(counts),
            "requests_without_usage": sum(r["usage"] is None for r in logs), "peak_requests": peak_requests,
            "offpeak_requests": len(logs) - peak_requests, "model_seconds_sum": round(seconds, 4),
            "estimated_yuan_known_usage": round(cost, 8)}


def requests(directory):
    path = directory / "requests.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def origins(arm, name, case):
    new = case["benchmark"] in ("scienceworld", "appworld")
    if arm in ("ant-signals", "loopx-matched"):
        return OUTPUT / arm / name
    if arm == "aider":
        return (OUTPUT / "aider-interactive" / name) if new or case["benchmark"] == "alfworld" else OLD / "aider-architect" / name
    return (OUTPUT if new else OLD) / arm / name


def expected_new(catalog):
    core = [n for n in catalog if not n.startswith("legacy-")]
    new = [n for n in core if catalog[n]["benchmark"] in ("scienceworld", "appworld")]
    interactive = [n for n in catalog if catalog[n]["benchmark"] in ("scienceworld", "appworld", "alfworld")]
    return {"ant-signals": core, "loopx-matched": core, "mini-swe-native": new,
            "aider-interactive": interactive, "codex-multi": new}


def summarize():
    catalog = cases()
    expected = expected_new(catalog)
    result = {"new_trials": {}, "core_composite": {}, "paired_controls": {}, "campaigns": {}, "missing_new": [], "legacy_aider": {}}
    all_new_logs = []
    children = []
    for arm, names in expected.items():
        rows, logs, operations = {}, [], 0
        for name in names:
            directory = OUTPUT / arm / name
            if not (directory / "grade.json").exists():
                result["missing_new"].append(arm + "/" + name)
                continue
            grade = read(directory / "grade.json")
            assert grade["task_id"] == catalog[name]["task_id"]
            rows[name] = grade
            case_logs = requests(directory)
            assert len(case_logs) <= 36, (arm, name)
            logs.extend(case_logs)
            if arm == "codex-multi":
                episode = read(directory / "episode.json")
                children.extend(x["id"] for x in episode["subagents"])
                operations += episode["tool_operations"]["total_docker_exec_count"]
        all_new_logs.extend(logs)
        result["new_trials"][arm] = {"scored": len(rows), "expected": len(names), "resolved": sum(g["reward"] for g in rows.values()),
            "results": rows, "api": None if arm == "codex-multi" else usage(logs),
            "docker_exec_attempts": operations if arm == "codex-multi" else None}
    assert len(children) == len(set(children))
    result["new_codex_unique_children"] = len(children)
    result["scored_new_deepseek_usage"] = usage(all_new_logs)
    billed_paths = list(OUTPUT.glob("*/*/requests.jsonl")) + list(OUTPUT.glob("infrastructure-interrupted/*/*/requests.jsonl"))
    billed_logs = [json.loads(line) for path in billed_paths for line in path.read_text().splitlines()]
    result["actual_new_deepseek_usage"] = usage(billed_logs)
    result["billed_log_paths"] = [str(path.relative_to(OUTPUT)) for path in billed_paths]
    for arm in ARMS:
        groups = {}
        for name, case in catalog.items():
            if name.startswith("legacy-"):
                continue
            directory = origins(arm, name, case)
            benchmark = case["benchmark"]
            group = groups.setdefault(benchmark, {"scored": 0, "resolved": 0, "passed": 0, "tests": 0,
                                                  "origins": {}, "case_metrics": {}, "logs": []})
            if not (directory / "grade.json").exists():
                continue
            grade = read(directory / "grade.json")
            assert grade["task_id"] == case["task_id"]
            group["scored"] += 1
            group["resolved"] += grade["reward"]
            group["passed"] += grade["tests"]["passed"]
            group["tests"] += grade["tests"]["tests"]
            group["origins"][name] = str(directory)
            group["logs"].extend(requests(directory))
            group["case_metrics"][name] = {k: grade[k] for k in ("reward", "steps", "moves", "score", "raw_score") if k in grade}
        for benchmark, group in groups.items():
            logs = group.pop("logs")
            group["api"] = None if arm == "codex-multi" else usage(logs)
            if benchmark == "scienceworld" and group["scored"]:
                group["original_clipped_mean_score"] = round(sum(x["score"] for x in group["case_metrics"].values()) / group["scored"], 4)
        result["core_composite"][arm] = groups
    for name in expected["aider-interactive"]:
        if name.startswith("legacy-") and (OUTPUT / "aider-interactive" / name / "grade.json").exists():
            result["legacy_aider"][name] = read(OUTPUT / "aider-interactive" / name / "grade.json")
    for directory in (OUTPUT / "campaigns").glob("*"):
        if (directory / "summary.json").exists():
            campaign = read(directory / "summary.json")
            result["campaigns"][directory.name] = campaign
            if campaign["arm"] in ("ant-signals", "loopx-matched"):
                result["paired_controls"][directory.name] = campaign
    result["new_trials_scored"] = sum(x["scored"] for x in result["new_trials"].values())
    write_json(OUTPUT / "aggregate.json", result)
    print("NEW SCORED", result["new_trials_scored"], "/117; MISSING", len(result["missing_new"]))
    for arm, groups in result["core_composite"].items():
        print(arm, {b: (x["resolved"], x["scored"]) for b, x in groups.items()})
    print("NEW DEEPSEEK", result["actual_new_deepseek_usage"])
    return result


if __name__ == "__main__":
    summarize()
