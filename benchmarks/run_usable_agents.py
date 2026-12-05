"""Run the Ant Swarm MVP, upstream mini-SWE-agent and upstream Aider architect."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from ant_swarm import CompatibleModel, run
from ant_swarm.models import Reply
from ant_swarm.world import Signal, Task
from . import usable_agents as default_suite
from .compare_swepro import SYSTEM, TOOLS
from .usable_agents import OUTPUT, ROOT, cases, docker, execute, grade, start, write_json

MAX_CALLS = 36


def model_url(arm, name):
    return f"http://127.0.0.1:8769/{arm}/{name}/v1"


def ant_episode(name, *, max_calls=MAX_CALLS, suite=default_suite):
    state = suite.start("ant-signals", name)
    directory = OUTPUT / "ant-signals" / name
    model = CompatibleModel(model_url("ant-signals", name), "deepseek-flash", api_key="local-benchmark",
                            max_tokens=3072, timeout=100, no_thinking=True)
    case = suite.cases()[name]
    messages = [{"role": "system", "content": case.get("system", SYSTEM)},
                {"role": "user", "content": case["instruction"]}]
    started = perf_counter()
    status = "call_budget_exhausted"
    for turn in range(1, max_calls + 1):
        reply = model.generate(messages, tools=TOOLS, tool_choice="required")
        record = {"turn": turn, "text": reply.text, "tool_calls": reply.tool_calls, "usage": reply.usage}
        with (directory / "trajectory.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(record) + "\n")
        if not reply.tool_calls:
            messages.extend([{"role": "assistant", "content": reply.text},
                             {"role": "user", "content": "Use terminal or finish to proceed."}])
            continue
        messages.append({"role": "assistant", "content": reply.text or None, "tool_calls": reply.tool_calls})
        for call in reply.tool_calls:
            try:
                args = json.loads(call["function"]["arguments"])
            except json.JSONDecodeError:
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": "Tool arguments were truncated or malformed. Send a shorter valid JSON object."})
                continue
            if call["function"]["name"] == "finish":
                status = "finished"
                result = {"output": "Submitted."}
            else:
                result = execute(state["container"], args["command"], timeout=60)
                result["output"] = result["output"][:10000]
                with (directory / "trajectory.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps({"event": "terminal", "turn": turn, "result": result}) + "\n")
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
        if status == "finished":
            break
    report = {"architecture": "ant-signals", "status": status, "calls": turn,
              "seconds": round(perf_counter() - started, 4)}
    write_json(directory / "episode.json", report)
    return Reply(json.dumps({"content": report}), model="coding-worker")


def ant(names, *, suite=default_suite):
    task = Task({name: {} for name in names}, tuple(names),
                lambda contents: [Signal(name, "Solve the public coding task") for name in names if not contents[name]])

    class Worker:
        def generate(self, messages):
            return ant_episode(json.loads(messages[1]["content"])["target"], suite=suite)

    run(task, Worker(), OUTPUT / f"ant-scheduler-{names[0]}", workers=3, max_calls=len(names))


def mini(name, *, suite=default_suite):
    import yaml
    import minisweagent
    from minisweagent.agents.default import DefaultAgent
    from minisweagent.environments.docker import DockerEnvironment
    from minisweagent.models.litellm_model import LitellmModel

    state = suite.start("mini-swe-native", name)
    directory = OUTPUT / "mini-swe-native" / name

    class AttachedDocker(DockerEnvironment):
        def _start_container(self):
            self.container_id = state["container"]

    config = yaml.safe_load((Path(minisweagent.__file__).parent / "config/mini.yaml").read_text())
    config["agent"].pop("mode", None)
    config["agent"].update(step_limit=MAX_CALLS, cost_limit=0, wall_time_limit_seconds=900,
                           output_path=directory / "trajectory.json")
    model = LitellmModel(**(config["model"] | {"model_name": "openai/deepseek-flash", "cost_tracking": "ignore_errors",
        "model_kwargs": {"api_base": model_url("mini-swe-native", name), "api_key": "local-benchmark",
                         "timeout": 100, "num_retries": 0, "max_tokens": 3072,
                         "extra_body": {"thinking": {"type": "disabled"}}}}))
    env = AttachedDocker(image=suite.cases()[name]["image"], cwd="/app", timeout=60)
    began = perf_counter()
    try:
        result = DefaultAgent(model, env, **config["agent"]).run(suite.cases()[name]["instruction"])
        report = {"architecture": "mini-swe-agent-2.4.6", "result": result,
                  "seconds": round(perf_counter() - began, 4)}
        write_json(directory / "episode.json", report)
    finally:
        env.container_id = None


def aider(name, *, suite=default_suite):
    state = suite.start("aider-architect", name)
    directory = OUTPUT / "aider-architect" / name
    workspace = directory / "workspace"
    workspace.mkdir()
    case = suite.cases()[name]
    if case.get("visible_dir"):
        shutil.copytree(case["visible_dir"], workspace, dirs_exist_ok=True)
    outputs = {"cancel-async-tasks": ["run.py"], "kv-store-grpc": ["server.py", "kv-store.proto"],
               "filter-js-from-html": ["filter.py"]}.get(name, ["solution.py"])
    for filename in outputs:
        (workspace / filename).touch()
    subprocess.run(["git", "init", str(workspace)], capture_output=True, check=True)
    instructions = case["instruction"] + "\n\nThe files in this workspace are copied to /app in the task container after you finish. Edit the requested relative filenames here.\n"
    task_file = directory / "aider-task.txt"
    task_file.write_text(instructions, encoding="utf-8")
    env = dict(os.environ, OPENAI_API_KEY="local-benchmark", OPENAI_API_BASE=model_url("aider-architect", name),
               AIDER_ANALYTICS="false", PYTHONUTF8="1")
    command = [sys.executable, "-m", "aider", "--model", "openai/deepseek-flash", "--architect",
               "--editor-model", "openai/deepseek-flash", "--weak-model", "openai/deepseek-flash",
               "--auto-accept-architect", "--message-file", str(task_file), "--yes-always",
               "--no-auto-commits", "--no-check-update", "--no-show-model-warnings", "--no-pretty", "--no-stream",
               "--no-analytics", "--no-gitignore", "--chat-history-file", str(directory / "chat.md"),
               "--llm-history-file", str(directory / "llm-history.log"), *outputs]
    for filename in case.get("read_files", []):
        command.extend(["--read", filename])
    began = perf_counter()
    with (directory / "console.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, cwd=workspace, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=900)
    docker("cp", str(workspace) + "/.", f"{state['container']}:/app")
    write_json(directory / "episode.json", {"architecture": "aider-architect-0.86.2", "exit": result.returncode,
               "seconds": round(perf_counter() - began, 4), "command": command})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("ant-signals", "mini-swe-native", "aider-architect"))
    parser.add_argument("--case", action="append")
    args = parser.parse_args()
    names = args.case or list(cases())
    if args.arm == "ant-signals":
        ant(names)
        for name in names:
            grade(args.arm, name)
    else:
        for name in names:
            (mini if args.arm == "mini-swe-native" else aider)(name)
            grade(args.arm, name)


if __name__ == "__main__":
    main()
