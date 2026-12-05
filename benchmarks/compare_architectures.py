"""Compare Ant Swarm and CooperBench's mini-SWE-agent v2 on one feature pair."""

import argparse
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from ant_swarm import CompatibleModel, run

from .pilot import COOPER_FILES, COOPER_REPO, _code_task, _make_patch, _write_json

MODEL = "deepseek-flash"
BASE_URL = "https://api.deepseek.com"
IMAGE = "akhatua/cooperbench-samuelcolvin-dirty-equals:task43"
ARMS = ("mini-swe-v2", "ant-signals", "ant-solo")
MAX_CALLS = 6
MAX_TOKENS = 1800
KEY_ENV = "ANT_SWARM_DEEPSEEK_KEY"


def _mini(directory, specs, key, max_calls):
    import litellm
    from cooperbench.agents import get_runner
    from cooperbench.agents.mini_swe_agent_v2.environments.docker import DockerEnvironment

    complete = litellm.completion
    execute = DockerEnvironment.execute
    requests = []

    def record_completion(*args, **kwargs):
        if len(requests) == max_calls:
            raise RuntimeError("model request budget exhausted")
        request = {"request": len(requests) + 1}
        requests.append(request)
        try:
            response = complete(*args, **kwargs)
        except Exception as exc:
            request["error"] = type(exc).__name__
            raise
        request["usage"] = response.usage.model_dump() if response.usage else None
        return response

    def bounded_execute(env, action, cwd="", *, timeout=None):
        return execute(env, action, cwd, timeout=min(timeout or 45, 45))

    def stop_container(env):
        # The upstream cleanup command uses POSIX shell syntax on Windows.
        if env.container_id:
            subprocess.run([env.config.executable, "stop", "--time", "2", env.container_id],
                           capture_output=True, timeout=30, check=True)
            env.container_id = None

    task = "\n\n---\n\n".join(f"## Feature {i}\n\n{spec}" for i, spec in enumerate(specs.values(), 2))
    config = {
        "backend": "docker",
        "git_network": "none",
        "agent": {"step_limit": max_calls, "cost_limit": 0, "compaction_enabled": False},
        "model": {"cost_tracking": "ignore_errors", "model_kwargs": {
            "api_base": BASE_URL, "max_tokens": MAX_TOKENS, "num_retries": 0, "timeout": 45,
            "extra_body": {"thinking": {"type": "disabled"}},
        }},
    }
    directory.mkdir()
    started = perf_counter()
    with (
        patch.dict(os.environ, {"OPENAI_API_KEY": key, "MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT": "1"}),
        patch.object(litellm, "completion", record_completion),
        patch.object(DockerEnvironment, "execute", bounded_execute),
        patch.object(DockerEnvironment, "cleanup", stop_container),
    ):
        result = get_runner("mini_swe_agent_v2").run(
            task=task, image=IMAGE, agent_id="solo", model_name=f"openai/{MODEL}",
            messaging_enabled=False, config=config,
        )
    summary = {"status": result.status, "calls": len(requests), "steps": result.steps,
               "elapsed_seconds": round(perf_counter() - started, 4),
               "submitted": bool(result.patch), "error": result.error}
    for filename, data in (("summary.json", summary), ("trajectory.json", result.messages),
                           ("requests.json", requests)):
        (directory / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str)
                                          .replace(key, "[redacted]") + "\n", encoding="utf-8")
    if result.patch:
        (directory / "candidate.patch").write_bytes(result.patch.encode("utf-8"))
    if not any(request.get("usage") for request in requests) and result.error:
        raise RuntimeError("mini-SWE-agent request failed; see its redacted summary and request logs")
    return summary


def _generate(args):
    key = os.environ[KEY_ENV]
    files = {name: (args.inputs / "cooper-source" / name).read_text(encoding="utf-8") for name in COOPER_FILES}
    specs = {f"feature{i}": (args.inputs / f"cooper-feature{i}.md").read_text(encoding="utf-8") for i in (2, 3)}
    task = _code_task(files, specs)
    model = CompatibleModel(BASE_URL, MODEL, api_key=key, max_tokens=MAX_TOKENS, no_thinking=True)
    args.out.mkdir(parents=True)
    for trial in range(args.trials):
        group = args.out / f"trial-{trial + 1:02}"
        group.mkdir()
        for arm in ARMS[trial % len(ARMS):] + ARMS[:trial % len(ARMS)]:
            directory = group / arm
            if arm == "mini-swe-v2":
                report = _mini(directory, specs, key, args.max_calls)
            else:
                report = run(task, model, directory, workers=2 if arm == "ant-signals" else 1,
                             max_calls=args.max_calls)
                if report["status"] == "passed":
                    candidate = _make_patch(files, task.editable, directory)
                    (directory / "candidate.patch").write_bytes(candidate.encode("utf-8"))
            print(group.name, arm, report["status"], "calls", report["calls"], flush=True)


def _grade(args):
    from cooperbench.eval.sandbox import test_solo

    tests = (args.inputs / "cooper-grade").resolve()

    def score(directory):
        candidate = directory / "candidate.patch"
        if candidate.is_file():
            report = test_solo(COOPER_REPO, 43, 2, 3, patch=candidate.resolve(),
                               backend="docker", dataset_dir=tests)
        else:
            report = {"feature1": {"passed": False}, "feature2": {"passed": False},
                      "both_passed": False, "error": None, "status": "no_submission"}
        _write_json(directory / "grade.json", report)
        return directory, report

    directories = sorted(summary.parent for summary in args.out.glob("trial-*/*/summary.json"))
    with ThreadPoolExecutor(2) as pool:
        for directory, report in pool.map(score, directories):
            print(directory.parent.name, directory.name, "MAC", report["feature1"]["passed"],
                  "email", report["feature2"]["passed"], "grader error", report["error"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("generate", "grade"))
    parser.add_argument("--inputs", type=Path, default=Path("runs/bench-inputs"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--max-calls", type=int, default=MAX_CALLS, help="Request budget per arm per trial")
    args = parser.parse_args()
    if args.stage == "generate":
        if not os.environ.get(KEY_ENV):
            parser.error(f"set {KEY_ENV} in the process environment")
        if min(args.trials, args.max_calls) < 1:
            parser.error("trials and max-calls must be positive")
        _generate(args)
    else:
        _grade(args)


if __name__ == "__main__":
    main()
