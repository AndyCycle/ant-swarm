"""Aggregate saved agent scores and model usage without making new model requests."""

import json
from collections import Counter
from statistics import median

from .usable_agents import OUTPUT, cases, write_json

ARMS = ("ant-signals", "mini-swe-native", "aider-architect", "codex-multi")


def summarize():
    catalog = cases()
    summary = {"cases": catalog, "arms": {}, "incomplete": []}
    for arm in ARMS:
        results = {}
        usage = Counter()
        total_requests = 0
        errors = 0
        model_request_seconds = 0.0
        terminal_operations = 0
        elapsed = []
        for name, case in catalog.items():
            directory = OUTPUT / arm / name
            if not (directory / "grade.json").exists():
                summary["incomplete"].append(f"{arm}/{name}")
                continue
            grade = json.loads((directory / "grade.json").read_text(encoding="utf-8"))
            assert grade["task_id"] == case["task_id"]
            assert grade["reward"] in (0, 1)
            if grade["reward"]:
                assert grade["tests"]["tests"] > 0
                assert grade["tests"]["passed"] == grade["tests"]["tests"]
            results[name] = grade
            if (directory / "requests.jsonl").exists():
                logs = [json.loads(line) for line in (directory / "requests.jsonl").read_text().splitlines()]
                total_requests += len(logs)
                assert len(logs) <= 36, (arm, name)
                for row in logs:
                    errors += int(row["status"] != 200)
                    model_request_seconds += row["seconds"]
                    usage.update({key: value for key, value in (row["usage"] or {}).items()
                                  if isinstance(value, int)})
            if (directory / "episode.json").exists():
                episode = json.loads((directory / "episode.json").read_text(encoding="utf-8"))
                if "seconds" in episode:
                    elapsed.append(episode["seconds"])
                if arm == "codex-multi":
                    assert len(episode["subagents"]) == 2
                    assert all(agent["fork_turns"] == "none" for agent in episode["subagents"])
                    operations = episode["tool_operations"]["total_docker_exec_count"]
                    assert operations <= 36
                    terminal_operations += operations
        assert usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"]
        cost = (usage["prompt_cache_hit_tokens"] * .02 + usage["prompt_cache_miss_tokens"]
                + usage["completion_tokens"] * 4) / 1_000_000
        benchmarks = {}
        for benchmark in ("terminal-bench-2", "bigcodebench-hard"):
            selected = [result for result in results.values() if result["benchmark"] == benchmark]
            benchmarks[benchmark] = {
                "scored": len(selected), "resolved": sum(result["reward"] for result in selected),
                "tests": sum(result["tests"].get("tests", 0) for result in selected),
                "passed": sum(result["tests"].get("passed", 0) for result in selected),
            }
        native_codex = arm == "codex-multi"
        summary["arms"][arm] = {"results": results, "benchmarks": benchmarks,
                                "requests": None if native_codex else total_requests,
                                "errors": None if native_codex else errors,
                                "usage": None if native_codex else dict(usage),
                                "estimated_yuan": None if native_codex else round(cost, 8),
                                "model_request_seconds": None if native_codex else round(model_request_seconds, 4),
                                "median_episode_seconds": median(elapsed) if elapsed else None,
                                "codex_terminal_operations": terminal_operations if arm == "codex-multi" else None,
                                "codex_model_usage": "not_exported" if arm == "codex-multi" else None}
    write_json(OUTPUT / "aggregate.json", summary)
    for arm, result in summary["arms"].items():
        print(arm, result["benchmarks"], "requests", result["requests"], "tokens", (result["usage"] or {}).get("total_tokens"),
              "yuan", result["estimated_yuan"], "codex_execs", result["codex_terminal_operations"])
    print("INCOMPLETE", summary["incomplete"])
    return summary


if __name__ == "__main__":
    summarize()
