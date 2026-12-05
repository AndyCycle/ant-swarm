"""Summarize original grades and measured usage for the fixed domain subsets."""

import json
from collections import Counter
from datetime import datetime

from .cross_domain import OUTPUT, cases, write_json

ARMS = ("ant-signals", "mini-swe-native", "aider-architect", "codex-multi")


def summarize(catalog=None):
    catalog = cases() if catalog is None else catalog
    result = {"arms": {}, "incomplete": [], "not_run": [
        {"arm": "aider-architect", "benchmark": "alfworld",
         "reason": "This fixed architect/editor batch interface was not adapted to interactive environments."}]}
    child_ids = []
    for arm in ARMS:
        rows, usage, returned_models = {}, Counter(), Counter()
        case_metrics = {}
        requests = errors = terminal_operations = 0
        request_seconds = episode_seconds = 0.0
        timing_exclusions = []
        for name, case in catalog.items():
            if arm == "aider-architect" and case["benchmark"] == "alfworld":
                continue
            path = OUTPUT / arm / name
            if not (path / "grade.json").exists():
                result["incomplete"].append(f"{arm}/{name}")
                continue
            grade = json.loads((path / "grade.json").read_text())
            assert grade["task_id"] == case["task_id"]
            rows[name] = grade
            logs = [json.loads(x) for x in (path / "requests.jsonl").read_text().splitlines()] if (path / "requests.jsonl").exists() else []
            assert len(logs) <= 36, (arm, name)
            requests += len(logs)
            item_usage = Counter()
            for item in logs:
                errors += item["status"] != 200
                usage.update({k: v for k, v in (item["usage"] or {}).items() if isinstance(v, int)})
                item_usage.update({k: v for k, v in (item["usage"] or {}).items() if isinstance(v, int)})
                returned_models[item["model"]] += 1
                request_seconds += item["seconds"]
            episode = json.loads((path / "episode.json").read_text())
            if arm == "codex-multi":
                children = episode["subagents"]
                assert len(children) == 2 and all(x["fork_turns"] == "none" for x in children)
                child_ids.extend(x["id"] for x in children)
                operations = episode["tool_operations"]["total_docker_exec_count"]
                assert operations <= 36
                terminal_operations += operations
                episode_seconds += (datetime.fromisoformat(episode["finished_at_utc"].replace("Z", "+00:00")) -
                                    datetime.fromisoformat(episode["started_at_utc"].replace("Z", "+00:00"))).total_seconds()
            else:
                if episode["seconds"] is None:
                    timing_exclusions.append(name)
                else:
                    episode_seconds += episode["seconds"]
            case_metrics[name] = {"requests": len(logs), "usage": dict(item_usage),
                "model_request_seconds": sum(item["seconds"] for item in logs)}
        assert usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"]
        cost = (usage["prompt_cache_hit_tokens"] * .02 + usage["prompt_cache_miss_tokens"] + usage["completion_tokens"] * 4) / 1e6
        benchmarks = {}
        for benchmark in dict.fromkeys(case["benchmark"] for case in catalog.values()):
            selected = [x for x in rows.values() if x["benchmark"] == benchmark]
            metrics = [case_metrics[name] for name in rows if catalog[name]["benchmark"] == benchmark]
            domain_usage = Counter()
            for item in metrics:
                domain_usage.update(item["usage"])
            measured = arm != "codex-multi" and bool(selected)
            benchmarks[benchmark] = {"scored": len(selected), "resolved": sum(x["reward"] for x in selected),
                "passed": sum(x["tests"]["passed"] for x in selected), "tests": sum(x["tests"]["tests"] for x in selected),
                "requests": sum(x["requests"] for x in metrics) if measured else None,
                "usage": dict(domain_usage) if measured else None,
                "model_request_seconds": round(sum(x["model_request_seconds"] for x in metrics), 4) if measured else None,
                "estimated_yuan": round((domain_usage["prompt_cache_hit_tokens"] * .02 + domain_usage["prompt_cache_miss_tokens"] + domain_usage["completion_tokens"] * 4) / 1e6, 8) if measured else None}
        native = arm == "codex-multi"
        result["arms"][arm] = {"results": rows, "benchmarks": benchmarks,
            "requests": None if native else requests, "errors": None if native else errors,
            "usage": None if native else dict(usage), "returned_models": None if native else dict(returned_models),
            "estimated_yuan": None if native else round(cost, 8),
            "model_request_seconds": None if native else round(request_seconds, 4),
            "episode_seconds_sum": None if timing_exclusions else round(episode_seconds, 4),
            "recorded_episode_seconds_partial": round(episode_seconds, 4), "timing_exclusions": timing_exclusions,
            "codex_terminal_operations": terminal_operations if native else None}
    assert len(child_ids) == len(set(child_ids))
    result["codex_unique_children"] = len(child_ids)
    write_json(OUTPUT / "aggregate.json", result)
    for arm, row in result["arms"].items():
        print(arm, row["benchmarks"], "requests", row["requests"], "tokens", (row["usage"] or {}).get("total_tokens"),
              "yuan", row["estimated_yuan"], "codex_ops", row["codex_terminal_operations"])
    print("INCOMPLETE", result["incomplete"])
    return result


if __name__ == "__main__":
    summarize()
