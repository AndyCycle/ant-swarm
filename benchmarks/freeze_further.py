"""Freeze the declared inputs, source and reference evidence before new candidates."""

import json
import shutil
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from . import further_suite as suite
from .usable_agents import OUTPUT, ROOT, docker, write_json


def freeze():
    catalog = suite.cases()
    old = json.loads((ROOT / "runs/expanded-eval-20261202/reference-validation.json").read_text())
    legacy = json.loads((ROOT / "runs/cross-domain-20261202/reference-validation.json").read_text())
    references = {}
    for name, case in catalog.items():
        if name in old:
            path = Path(old[name]["grade"])
        elif name.startswith("legacy-"):
            path = Path(legacy[name.removeprefix("legacy-")]["grade"])
        else:
            path = OUTPUT / "oracle" / name / "grade.json"
        grade = json.loads(path.read_text())
        assert grade["reward"] == 1 and grade["task_id"] == case["task_id"]
        references[name] = {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(), "tests": grade["tests"]}
    write_json(OUTPUT / "reference-validation.json", references)
    write_json(OUTPUT / "cases-frozen.json", catalog)
    protocol = {"api_model": "deepseek-flash", "official_mapping": "DeepSeek-V4.1-Flash-1017",
        "thinking": "disabled", "requests_per_trial": 36, "max_output_tokens": 3072, "workers": 3,
        "old24_executor": "matched-terminal-v1 shared function; original60-second terminal cap",
        "new12_terminal_seconds": 120, "native_mini_aider_wall_seconds": 900,
        "scienceworld": {"interface": "original full Python reset/step; filter valid only after call",
                         "simplifications": "", "native_move_limit": 200, "submitted_command_limit": 200,
                         "score": "original score clipped0..100; full raw1.0 and native_completed"},
        "appworld": {"version": "0.1.3.post1", "data": "0.1.0", "random_seed": 100,
                     "submitted_cell_limit": 200, "native_max_interactions": 1000,
                     "native_api_calls_per_interaction": 1000, "native_execution_timeout": 100,
                     "execution_ground_truth": False, "scorer": "original evaluate_task in private container"},
        "aider_adapter": "native architect/editor + sandbox-controller-v1; persistent architect; native editor lifecycle",
        "loopx_commit": "8f6e88cb2a0fb76aba32bce979ba51293c1981f8", "loopx_lease_default_seconds": 2700,
        "paired_order": "six-task benchmark cohorts; Loopx/Ant first alternates by benchmark",
        "codex": {"new_tasks": 12, "main": 1, "fresh_children_per_task": 2, "fork_turns": "none",
                  "combined_docker_exec_cap": 36, "model": "inherited_default", "token_cost": None},
        "expected_new_trials": 117, "expected_deepseek_trials": 105, "expected_new_codex_children": 24,
        "core_unique_tasks": 36, "core_arms": 5, "core_composite_trials": 180,
        "extra": "freshAnt24 repeats priorAnt24; three legacy ALFWorld Aider fills are separately reported",
        "api_not_before": "2026-12-02T12:00:00+08:00", "repetitions_per_new_combination": 1}
    write_json(OUTPUT / "protocol-frozen.json", protocol)
    names = ["matched_executor.py", "loopx_matched.py", "aider_controller.py", "further_gateway.py", "further_suite.py",
             "further_mini.py", "run_further.py", "freeze_further.py", "compare_loopx.py", "cross_domain.py",
             "expanded_suite.py", "expanded_static.py", "expanded_sql.py", "usable_agents.py", "compare_swepro.py"]
    sources = [ROOT / "benchmarks" / n for n in names]
    sources += list((ROOT / "benchmarks/further_runtime").glob("*"))
    sources += [ROOT / "ant_swarm" / n for n in ("models.py", "runner.py", "world.py")]
    hashes = {}
    for path in sources:
        if not path.is_file():
            continue
        name = path.relative_to(ROOT).as_posix()
        target = OUTPUT / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        hashes[name] = sha256(path.read_bytes()).hexdigest()
    write_json(OUTPUT / "implementation-sha256.json", hashes)
    images = {tag: docker("image", "inspect", "--format", "{{.Id}}", tag).stdout.decode().strip()
              for tag in (suite.IMAGE, suite.APP_IMAGE, suite.SCI_IMAGE, "antswarm-cross-domain:20261202")}
    write_json(OUTPUT / "runtime-images.json", images)
    core_checks = sum(r["tests"]["tests"] for name, r in references.items() if not name.startswith("legacy-"))
    assert len(references) == 39 and core_checks == 95
    manifest = {"utc": datetime.now(UTC).isoformat(), "case_count": 39, "core_case_count": 36,
                "expected_new_trials": 117, "expected_deepseek_trials": 105, "expected_codex_trials": 12,
                "reference_tasks": len(references), "core_reference_checks": core_checks,
                "cases_sha256": sha256((suite.INPUTS / "cases.json").read_bytes()).hexdigest(),
                "protocol_sha256": sha256((OUTPUT / "protocol-frozen.json").read_bytes()).hexdigest()}
    with (OUTPUT / "frozen-manifest.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, indent=2)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    freeze()
