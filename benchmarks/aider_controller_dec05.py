"""Native Aider architect/editor with sandbox execution and observation feedback."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Lock
from time import perf_counter
from urllib.request import urlopen

from .usable_agents import OUTPUT, docker, execute, write_json


class BudgetExhausted(Exception):
    pass


def run(name, *, suite):
    began = perf_counter()
    state = suite.start("aider-interactive", name)
    setup_seconds = perf_counter() - began
    directory = OUTPUT / "aider-interactive" / name
    workspace = directory / "workspace"
    workspace.mkdir()
    docker("cp", f"{state['container']}:/app/.", str(workspace))
    (workspace / "controller.py").write_text("# Write the sandbox controller here.\n", encoding="utf-8")
    subprocess.run(["git", "init", str(workspace)], capture_output=True, check=True)
    config = {"case": name, "container": state["container"], "directory": str(directory.resolve()),
              "workspace": str(workspace.resolve()), "instruction": suite.cases()[name]["instruction"],
              "read_files": suite.cases()[name].get("read_files", []), "fixture_setup_seconds": setup_seconds,
              "terminal_timeout": suite.cases()[name].get("terminal_timeout", 60)}
    write_json(directory / "controller-config.json", config)
    adapter_prepare_seconds = perf_counter() - began - setup_seconds
    env = dict(os.environ, OPENAI_API_KEY="local-benchmark",
               OPENAI_API_BASE=f"http://127.0.0.1:8769/aider-interactive/{name}/v1",
               AIDER_ANALYTICS="false", PYTHONUTF8="1")
    command = [sys.executable, "-u", "-m", "benchmarks.aider_controller_dec05", "--child", str(directory / "controller-config.json")]
    started = perf_counter()
    with (directory / "console.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(command, cwd=Path(__file__).resolve().parents[1], env=env,
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            exit_code = process.wait(timeout=900)
        except subprocess.TimeoutExpired:
            # Windows venv redirectors can have a real interpreter child; stop this owned tree.
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=True)
            process.wait()
            report = {"architecture": "aider-architect-0.86.2", "adapter": "sandbox-controller-v2-budget-stop",
                      "status": "wall_time_exhausted", "seconds": round(perf_counter() - started, 4),
                      "fixture_setup_seconds": setup_seconds, "exit": process.returncode}
            write_json(directory / "episode.json", report)
        else:
            if exit_code and not (directory / "episode.json").exists():
                raise RuntimeError(f"Aider child failed ({exit_code}); inspect {directory / 'console.log'}")
            report = json.loads((directory / "episode.json").read_text())
            report.update(native_loop_seconds=report["seconds"], seconds=round(perf_counter() - started, 4),
                          case_wall_seconds=round(perf_counter() - began, 4),
                          adapter_prepare_seconds=round(adapter_prepare_seconds, 4), exit=exit_code)
            write_json(directory / "episode.json", report)
            if exit_code:
                print("Aider native error retained", name, report["error"], flush=True)
    print("Aider candidate ended", name, flush=True)


def child(config_path):
    import importlib.metadata
    from aider.coders import Coder
    from aider.io import InputOutput
    from aider.models import Model

    assert importlib.metadata.version("aider-chat") == "0.86.2"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    directory, workspace = Path(config["directory"]), Path(config["workspace"])
    os.chdir(workspace)
    budget_url = f"http://127.0.0.1:8769/aider-interactive/{config['case']}/budget"
    model = Model("openai/deepseek-flash", weak_model="openai/deepseek-flash", editor_model="openai/deepseek-flash")
    # All three role names resolve to this same native Model object.
    # Match the other arms by omitting sampling overrides at the API boundary.
    model.use_temperature = False
    model.extra_params = dict(model.extra_params or {}, max_tokens=3072, timeout=100, num_retries=0,
                              extra_body={"thinking": {"type": "disabled"}})
    original_send, lock = model.send_completion, Lock()
    send_attempts = 0

    def limited_send(*args, **kwargs):
        nonlocal send_attempts
        with lock:
            with urlopen(budget_url, timeout=10) as response:
                budget = json.load(response)
            if budget["used"] >= budget["limit"]:
                raise BudgetExhausted()
            send_attempts += 1
            return original_send(*args, **kwargs)

    model.send_completion = limited_send
    io = InputOutput(yes=True, pretty=False, fancy_input=False,
                     chat_history_file=str(directory / "chat.md"), llm_history_file=str(directory / "llm-history.log"))
    coder = Coder.create(main_model=model, edit_format="architect", io=io, fnames=["controller.py"],
                         read_only_fnames=["environment.py", "environment.json", *config["read_files"]],
                         auto_accept_architect=True, auto_commits=False, stream=False, detect_urls=False,
                         suggest_shell_commands=False, auto_lint=True, auto_test=False,
                         cache_prompts=False, num_cache_warming_pings=0)
    original_coder_send = Coder.send

    def observed_send(self, *args, **kwargs):
        with (directory / "native-coder-events.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps({"event": "native_send", "edit_format": self.edit_format,
                                  "coder_identity": id(self), "message_count": len(args[0])}) + "\n")
        return original_coder_send(self, *args, **kwargs)

    Coder.send = observed_send
    started = perf_counter()
    tool_seconds = 0.0
    terminal_calls = coder_runs = 0
    status = "request_budget_exhausted"

    def terminal(command):
        nonlocal tool_seconds, terminal_calls
        began = perf_counter()
        result = execute(config["container"], command, timeout=config["terminal_timeout"])
        tool_seconds += perf_counter() - began
        terminal_calls += 1
        with (directory / "terminal.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps({"command": command, "result": result}) + "\n")
        return result

    def model_output(result):
        return dict(result, output=result["output"][:10000])

    observation = terminal("python environment.py observe")
    message = (config["instruction"] + "\n\nSandbox controller interface: Edit the relative file controller.py in this "
               "workspace. The harness copies your files into /app in the task container and runs `python controller.py`. "
               "The script can call `python environment.py observe` and `python environment.py 'COMMAND'` using subprocess "
               "to inspect and act. It may run an action segment, reading responses as it proceeds, just like a terminal script. "
               "Print the actual responses. Return so the harness can feed results back to this same architect session. "
               "Preserve the supplied bridge/config/input files. All execution occurs in the task container; edit relative "
               "workspace files here. Stop when the public environment says done. All architect/editor/summary requests "
               "share one36-request budget; keep scripts concise.\n\nInitial public observation:\n" + json.dumps(model_output(observation)))
    error = None
    try:
        while True:
            with urlopen(budget_url, timeout=10) as response:
                budget = json.load(response)
            if budget['used'] >= budget['limit']:
                break
            coder_runs += 1
            coder.run(with_message=message, preproc=False)
            docker("cp", str(workspace) + "/.", f"{config['container']}:/app")
            result = terminal("python controller.py")
            observation = terminal("python environment.py observe")
            assert observation["exit"] == 0, observation
            visible = json.loads(observation["output"])
            if visible["done"]:
                status = "environment_ended"
                break
            message = ("Sandbox execution result and current public observation follow. Continue editing controller.py "
                       "to finish the task; preserve prior environment state.\n" + json.dumps({"execution": model_output(result),
                                                                                           "observation": model_output(observation)}))
    except BudgetExhausted:
        status = "request_budget_exhausted"
    except Exception as exc:
        status, error = "native_process_error", {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        report = {"architecture": "aider-architect-0.86.2", "adapter": "sandbox-controller-v2-budget-stop", "status": status,
                  "seconds": round(perf_counter() - started, 4), "fixture_setup_seconds": config["fixture_setup_seconds"],
                  "tool_seconds": round(tool_seconds, 4), "terminal_calls": terminal_calls, "coder_runs": coder_runs,
                  "model_send_attempts": send_attempts, "architect_format": coder.edit_format,
                  "editor_format": model.editor_edit_format, "roles_model": model.name, "error": error}
        write_json(directory / "episode.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--child", type=Path, required=True)
    child(parser.parse_args().child)
