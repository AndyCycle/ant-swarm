"""Audit completed frozen trials and account for excluded infrastructure usage."""

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .expanded_suite import INPUTS, OUTPUT, ROOT, cases
from .usable_agents import write_json


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def usage_summary(logs):
    usage = Counter()
    for item in logs:
        usage.update({k: v for k, v in (item["usage"] or {}).items() if isinstance(v, int)})
    return {"requests": len(logs), "errors": sum(x["status"] != 200 for x in logs),
            "requests_with_usage": sum(x["usage"] is not None for x in logs),
            "requests_without_usage": sum(x["usage"] is None for x in logs),
            "usage": dict(usage),
            "estimated_yuan": round((usage["prompt_cache_hit_tokens"] * .02 +
                                     usage["prompt_cache_miss_tokens"] +
                                     usage["completion_tokens"] * 4) / 1e6, 8),
            "model_request_seconds": round(sum(x["seconds"] for x in logs), 4)}


def audit():
    catalog = cases()
    manifest = read(OUTPUT / "frozen-manifest.json")
    references = read(OUTPUT / "reference-validation.json")
    frozen_at = datetime.fromisoformat(manifest["utc"])
    assert references.keys() == catalog.keys()
    assert sum(x["tests"]["tests"] for x in references.values()) == 62
    assert all(read(Path(x["grade"]))["reward"] == 1 for x in references.values())
    for name, path in (("cases", INPUTS / "cases.json"), ("protocol", INPUTS / "protocol.json")):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == manifest[name + "_sha256"]
    fingerprints = read(OUTPUT / "implementation-sha256.json")
    changed = [name for name, digest in fingerprints.items()
               if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest]
    # Only result-processing code changed to retain unknown recovery timing.
    assert set(changed) <= {"benchmarks/summarize_cross_domain.py"}, changed
    image_ids, children, primary_logs, initial, primary_paths = set(), [], [], {}, set()
    scored = preserved_inputs = 0
    codex_operations = {}
    criteria = Counter()
    for arm in ("ant-signals", "mini-swe-native", "aider-architect", "codex-multi"):
        for name, case in catalog.items():
            if arm == "aider-architect" and case["benchmark"] == "alfworld":
                continue
            directory = OUTPUT / arm / name
            grade, episode, state = [read(directory / filename) for filename in
                                     ("grade.json", "episode.json", "environment.json")]
            assert grade["task_id"] == case["task_id"]
            tests = grade["tests"]
            assert tests["tests"] > 0
            assert tests["tests"] == sum(tests.get(k, 0) for k in ("passed", "failed", "errors", "skipped"))
            assert grade["reward"] in (0, 1) and grade["resolved"] == bool(grade["reward"])
            criteria[arm] += tests["tests"]
            image_ids.add(state["image_id"])
            assert state["image_id"] == references[name]["image_id"]
            scored += 1
            if case.get("visible_dir"):
                visible = Path(case["visible_dir"])
                for source in visible.rglob("*"):
                    if source.is_file():
                        candidate = directory / "candidate-files" / source.relative_to(visible)
                        assert candidate.read_bytes() == source.read_bytes(), (arm, name, source.name)
                        preserved_inputs += 1
            if arm == "codex-multi":
                assert datetime.fromisoformat(episode["started_at_utc"].replace("Z", "+00:00")) >= frozen_at
                assert len(episode["subagents"]) == 2
                assert all(x["fork_turns"] == "none" for x in episode["subagents"])
                children.extend(x["id"] for x in episode["subagents"])
                operations = episode["tool_operations"]
                assert operations["subagent_docker_exec_count"] == sum(x["docker_exec_count"] for x in episode["subagents"])
                assert operations["total_docker_exec_count"] == (operations["main_docker_exec_count"] +
                                                                operations["subagent_docker_exec_count"])
                assert operations["total_docker_exec_count"] <= 36
                codex_operations[name] = operations["total_docker_exec_count"]
            else:
                log_path = directory / "requests.jsonl"
                primary_paths.add(log_path)
                logs = [json.loads(x) for x in log_path.read_text().splitlines()]
                assert len(logs) <= 36
                assert all(x["requested_model"] == "deepseek-flash" and x["thinking"] == "disabled"
                           and x["max_output_tokens"] == 3072 for x in logs)
                primary_logs.extend(logs)
            if case["benchmark"] == "alfworld":
                observation = read(directory / "initial-observation.json")
                assert "admissible_commands" not in observation
                assert observation == initial.setdefault(name, observation)
                bridge = directory / "candidate-files"
                assert (bridge / "environment.py").read_bytes() == (ROOT / "benchmarks/cross_domain_runtime/environment.py").read_bytes()
                assert read(bridge / "environment.json")["url"] == state["backend_url"].replace("127.0.0.1", "host.docker.internal")
                trajectory = read(directory / "environment-trajectory.json")
                assert grade["steps"] == trajectory["steps"] == len(trajectory["trace"])
                assert grade["reward"] == int(trajectory["won"])
                assert grade["steps"] <= 50
    assert scored == 90 and len(image_ids) == 1
    assert primary_paths == set(OUTPUT.glob("*/*/requests.jsonl"))
    assert len(children) == len(set(children)) == 48
    assert dict(criteria) == {"ant-signals": 62, "mini-swe-native": 62, "aider-architect": 56, "codex-multi": 62}
    excluded = []
    invalid_logs = []
    for path in (OUTPUT / "infrastructure-interrupted").glob("*/*/invalidation.json"):
        logs = [json.loads(x) for x in (path.parent / "requests.jsonl").read_text().splitlines()]
        excluded.append({"path": str(path.parent.relative_to(OUTPUT)), **read(path), **usage_summary(logs)})
        invalid_logs.extend(logs)
    all_logs = primary_logs + invalid_logs
    assert all(datetime.fromisoformat(x["utc"]) >= frozen_at for x in all_logs)
    local_times = [datetime.fromisoformat(x["utc"]).astimezone(timezone(timedelta(hours=8))) for x in all_logs]
    assert all(t.weekday() >= 5 or not (9 <= t.hour < 12 or 14 <= t.hour < 18) for t in local_times)
    result = {"primary_trials": scored, "reference_tasks": manifest["reference_tasks"],
              "api_usage_scope": "DeepSeek gateway only; Codex model usage not exported",
              "reference_checks": manifest["reference_checks"], "unique_codex_children": len(children),
              "codex_per_case_docker_exec_attempts": codex_operations,
              "graded_criteria_by_arm": dict(criteria),
              "image_ids": sorted(image_ids), "frozen_inputs_unchanged": True,
              "unchanged_visible_input_copies": preserved_inputs,
              "postfreeze_result_processor_changes": changed,
              "primary_api_usage": usage_summary(primary_logs),
              "infrastructure_invalid_attempts": excluded,
              "all_actual_api_usage": usage_summary(all_logs),
              "all_recorded_requests_offpeak": True,
              "first_local_request": min(local_times).isoformat(),
              "last_local_request": max(local_times).isoformat(),
              "identical_initial_observations_without_action_menu": len(initial)}
    write_json(OUTPUT / "audit.json", result)
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    audit()
