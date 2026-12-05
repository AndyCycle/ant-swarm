"""Audit the full further run, matched request protocols and coverage origins."""

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from . import further_suite as suite
from .summarize_further import ARMS, expected_new, origins, read, requests, summarize
from .usable_agents import OUTPUT, ROOT, write_json


def audit_sources():
    frozen = read(OUTPUT / "implementation-sha256.json")
    changed = [name for name, digest in frozen.items()
               if sha256((ROOT / name).read_bytes()).hexdigest() != digest]
    if not changed:
        return []
    amendment = read(OUTPUT / "source-amendment.json")
    assert changed == ["benchmarks/run_further.py"] == [amendment["file"]], changed
    directory = OUTPUT / "source-amendments/native-child-environment"
    before = (directory / "run_further.before.py").read_bytes()
    after = (ROOT / amendment["file"]).read_bytes()
    assert sha256(before).hexdigest() == frozen[amendment["file"]] == amendment["before_sha256"]
    assert sha256(after).hexdigest() == amendment["after_sha256"]
    assert after == (directory / "run_further.after.py").read_bytes()
    expected = before.decode().replace("import argparse\n", "import argparse\nimport os\n", 1).replace(
        "cwd=ROOT, stdout=stream", "cwd=ROOT, env=dict(os.environ), stdout=stream", 1)
    assert after.decode() == expected
    retained = read(directory / "pre-existing-episodes.json")
    assert len(retained) == amendment["pre_existing_episodes"] == 111
    assert all(sha256((OUTPUT / name).read_bytes()).hexdigest() == digest for name, digest in retained.items())
    probe = read(OUTPUT / amendment["reproduction"])
    assert probe["before"]["exit"] == probe["after_patch_explicit_mapping"]["exit"] == 0
    assert probe["after_patch_inherited"]["exit"] == 128
    assert probe["python_mapping_keeps_empty_keys"]
    return [amendment]


def audit():
    catalog = suite.cases()
    manifest = read(OUTPUT / "frozen-manifest.json")
    assert sha256((suite.INPUTS / "cases.json").read_bytes()).hexdigest() == manifest["cases_sha256"]
    assert sha256((OUTPUT / "protocol-frozen.json").read_bytes()).hexdigest() == manifest["protocol_sha256"]
    amendments = audit_sources()
    data = summarize()
    assert not data["missing_new"], data["missing_new"]
    assert data["new_trials_scored"] == 117
    expected = expected_new(catalog)
    images = read(OUTPUT / "runtime-images.json")
    children = []
    total_ops = 0
    frozen_at = datetime.fromisoformat(manifest["utc"])
    not_before = datetime.fromisoformat(read(OUTPUT / "protocol-frozen.json")["api_not_before"])
    route_paths = set()
    for arm, names in expected.items():
        for name in names:
            directory = OUTPUT / arm / name
            state, episode, grade = [read(directory / filename) for filename in ("environment.json", "episode.json", "grade.json")]
            assert state["image_id"] == images[catalog[name]["image"]]
            assert grade["task_id"] == catalog[name]["task_id"]
            assert grade["tests"]["tests"] > 0
            assert grade["reward"] in (0, 1) and grade["resolved"] == bool(grade["reward"])
            if catalog[name]["benchmark"] in ("scienceworld", "appworld"):
                assert state["backend_image_id"] == images[catalog[name]["backend_image"]]
                assert state["admin_transport"] == "owned-docker-exec-localhost"
            if arm == "codex-multi":
                assert datetime.fromisoformat(episode["start_utc"].replace("Z", "+00:00")) >= frozen_at
                assert len(episode["subagents"]) == 2
                assert all(c["fork_turns"] == "none" for c in episode["subagents"])
                children.extend(c["id"] for c in episode["subagents"])
                operations = episode["tool_operations"]
                assert operations["subagent_docker_exec_count"] == sum(c["docker_exec_count"] for c in episode["subagents"])
                assert operations["total_docker_exec_count"] == operations["main_docker_exec_count"] + operations["subagent_docker_exec_count"]
                assert operations["total_docker_exec_count"] <= 36
                total_ops += operations["total_docker_exec_count"]
            else:
                logs = requests(directory)
                route_paths.add(directory / "requests.jsonl")
                assert 0 < len(logs) <= 36
                for row in logs:
                    assert row["requested_model"] == "deepseek-flash" and row["thinking"] == "disabled"
                    assert row["max_output_tokens"] == 3072
                    assert datetime.fromisoformat(row["requested_at_utc"]) >= not_before
                    if amendments and arm == "aider-interactive" and catalog[name]["benchmark"] == "appworld":
                        assert datetime.fromisoformat(row["requested_at_utc"]) >= datetime.fromisoformat(amendments[0]["utc"])
    assert len(children) == len(set(children)) == 24
    assert route_paths == set(OUTPUT.glob("*/*/requests.jsonl"))
    paired = {}
    for name in expected["ant-signals"]:
        left = read(OUTPUT / "ant-signals" / name / "executor-protocol.json")
        right = read(OUTPUT / "loopx-matched" / name / "executor-protocol.json")
        assert left == right, name
        paired[name] = left["sha256"]
    initial = {}
    preserved = 0
    core_count = 0
    for arm in ARMS:
        for name, case in catalog.items():
            if name.startswith("legacy-"):
                continue
            directory = origins(arm, name, case)
            assert (directory / "grade.json").exists()
            core_count += 1
            if case.get("visible_dir"):
                visible = Path(case["visible_dir"])
                for source in visible.rglob("*"):
                    if source.is_file():
                        assert (directory / "candidate-files" / source.relative_to(visible)).read_bytes() == source.read_bytes(), (arm, name, source.name)
                        preserved += 1
            else:
                observation = read(directory / "initial-observation.json")
                assert observation == initial.setdefault(name, observation), (arm, name)
                if case["benchmark"] in ("scienceworld", "appworld"):
                    for filename in ("environment.py", "TASK.txt"):
                        assert (directory / "candidate-files" / filename).read_bytes() == (suite.INPUTS / "visible" / name / filename).read_bytes()
                        preserved += 1
                    state = read(directory / "environment.json")
                    assert read(directory / "candidate-files/environment.json")["url"] == state["backend_url"]
                    trace = read(directory / "environment-trajectory.json")
                    assert len(trace["trace"]) == trace["steps"] <= 200
                    if case["benchmark"] == "scienceworld":
                        grade = read(directory / "grade.json")
                        assert grade["reward"] == int(trace["raw_score"] == 1.0 and trace["native_completed"])
                else:
                    assert "admissible_commands" not in observation
    assert core_count == 180 and len(paired) == 36 and len(initial) == 18
    loopx = {}
    for path in OUTPUT.glob("loopx-control-matched-*/summary.json"):
        report = read(path)
        assert report["tasks"] == report["quota_checks"] == report["slots_spent"] == 6
        loopx[path.parent.name] = report
    assert len(loopx) == 6
    result = {"new_trials": 117, "core_composite_trials": core_count, "core_tasks": 36, "new_domains": 2,
        "all_frozen_implementations_unchanged": not amendments,
        "all_frozen_worker_and_grader_implementations_unchanged": True,
        "declared_driver_source_amendments": amendments,
        "paired_identical_initial_request_protocols": len(paired),
        "paired_protocol_sha256": paired, "new_codex_unique_children": len(children), "new_codex_docker_exec_attempts": total_ops,
        "identical_public_initial_observation_cases": len(initial), "unchanged_public_file_copies": preserved,
        "loopx_native_authority_campaigns": loopx, "actual_new_deepseek_usage": data["actual_new_deepseek_usage"],
        "references": manifest["reference_tasks"], "core_reference_checks": manifest["core_reference_checks"],
        "original_results_reused_with_explicit_origins": True, "legacy_aider_extra_trials": len(data["legacy_aider"])}
    write_json(OUTPUT / "audit.json", result)
    print(json.dumps({k: v for k, v in result.items() if k not in ("paired_protocol_sha256", "loopx_native_authority_campaigns")}, indent=2))
    return result


if __name__ == "__main__":
    audit()
