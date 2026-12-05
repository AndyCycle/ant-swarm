"""Run real pinned Codex CLI, using the common sandbox executor via MCP."""

import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from .prepare_codex_deepseek import DIRECTORY
from .usable_agents import OUTPUT, ROOT, write_json

CLI = ROOT / "runs/bench-inputs/codex-cli-01740/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
PYTHON = Path(sys.executable)
ARM = "codex-deepseek"

BRIDGE_INSTRUCTIONS = """Use the sandbox MCP terminal for all task commands and filesystem operations. Its working
directory is /app inside the task's isolated Linux container. All provided task files and project sources are there.
The local CLI directory only carries the task instructions and transport configuration. Read, edit and verify the
task using sandbox terminal commands. Keep any temporary checks in /tmp. You may use native planning and delegate
to at most two subagents; all agents share the same task state and the total36-model-request budget. Every provider
request has at most3072 output tokens. Preserve supplied data and bridge files. Record a candidate using sandbox
finish when ready, then the main agent should end with a final response. Hidden grading occurs after execution.
"""


def configure(directory, state, case, *, api_base=None):
    home, public = directory / "cli-home", directory / "cli-workspace"
    home.mkdir(parents=True)
    public.mkdir()
    shutil.copyfile(DIRECTORY / "models.benchmark.json", home / "models.json")
    (public / "TASK.txt").write_text(case["instruction"], encoding="utf-8")
    config = {"container": state["container"], "directory": str(directory.resolve()),
              "terminal_timeout": case.get("terminal_timeout", 60)}
    write_json(directory / "mcp-config.json", config)
    base = api_base or f"http://127.0.0.1:8769/{ARM}/{directory.name}/v1"
    quote = json.dumps
    settings = f'''model = "deepseek-flash"
model_provider = "deepseek_benchmark"
model_reasoning_effort = "none"
model_catalog_json = {quote((home / "models.json").resolve().as_posix())}
approval_policy = "never"
sandbox_mode = "danger-full-access"
web_search = "disabled"
suppress_unstable_features_warning = true
mcp_optional_startup_grace_ms = 0
developer_instructions = {quote(BRIDGE_INSTRUCTIONS)}

[model_providers.deepseek_benchmark]
name = "DeepSeek benchmark"
base_url = {quote(base)}
wire_api = "responses"
env_key = "BENCHMARK_LOCAL_API_KEY"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
stream_idle_timeout_ms = 120000

[features]
shell_tool = false
apps = false
plugins = false
computer_use = false
browser_use = false
browser_use_external = false
in_app_browser = false
view_image = false
image_generation = false
workspace_dependencies = false
goals = false
shell_snapshot = false
code_mode = false
code_mode_host = false
standalone_web_search = false
enable_request_compression = false
unbounded_connection_retries = false

[features.multi_agent_v2]
enabled = true
max_concurrent_threads_per_session = 2
expose_spawn_agent_model_overrides = false

[agents]
enabled = true
max_concurrent_threads_per_session = 2
max_depth = 1
default_subagent_model = "deepseek-flash"
default_subagent_reasoning_effort = "none"

[mcp_servers.sandbox]
command = {quote(PYTHON.as_posix())}
args = ["-u", "-m", "benchmarks.codex_mcp_terminal", "--config", {quote((directory / "mcp-config.json").resolve().as_posix())}]
cwd = {quote(ROOT.as_posix())}
startup_timeout_sec = 30
tool_timeout_sec = 150
required = true

[projects.{quote(public.resolve().as_posix())}]
trust_level = "trusted"
'''
    (home / "config.toml").write_text(settings, encoding="utf-8")
    return home, public


def launch(directory, home, public, instruction, *, wall_limit=900):
    env = dict(os.environ, CODEX_HOME=str(home.resolve()), BENCHMARK_LOCAL_API_KEY="local-benchmark", PYTHONUTF8="1")
    command = [str(CLI), "exec", "--json", "--ephemeral", "--trust", "--strict-config", "--ignore-rules",
               "--skip-git-repo-check", "-C", str(public.resolve()), "-"]
    started = perf_counter()
    began = datetime.now(UTC).isoformat()
    status = "completed"
    with (directory / "codex-events.jsonl").open("w", encoding="utf-8") as out, \
            (directory / "codex-stderr.log").open("w", encoding="utf-8") as err:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=out, stderr=err,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            process.communicate(instruction.encode(), timeout=wall_limit)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=True)
            process.wait()
            status = "wall_time_exhausted"
    return {"architecture": "codex-cli-0.174.0", "provider": "deepseek-flash", "executor": "matched-terminal-v1 via MCP",
            "status": status, "exit": process.returncode, "seconds": round(perf_counter() - started, 4),
            "started_at_utc": began, "finished_at_utc": datetime.now(UTC).isoformat(), "wall_limit_seconds": wall_limit,
            "maximum_subagents": 2, "maximum_contexts_including_main": 3, "command": command}


def run(name, *, suite):
    started = perf_counter()
    state = suite.start(ARM, name)
    fixture = perf_counter() - started
    directory = OUTPUT / ARM / name
    case = suite.cases()[name]
    home, public = configure(directory, state, case)
    report = launch(directory, home, public, case["instruction"])
    terminal = [json.loads(line) for path in directory.glob("mcp-terminal-*.jsonl") for line in path.read_text().splitlines()]
    report.update(fixture_setup_seconds=round(fixture, 4), case_wall_seconds=round(perf_counter() - started, 4),
                  terminal_calls=sum(r["event"] == "terminal" for r in terminal),
                  tool_seconds=round(sum(r.get("seconds", 0) for r in terminal), 4))
    write_json(directory / "episode.json", report)
    print("CODEX CLI CANDIDATE ENDED", name, report["exit"], flush=True)
