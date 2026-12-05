"""Run four schedulers with one coding worker on three SWE-bench Pro V2 HARD tasks."""

import argparse
import ast
import asyncio
import json
import os
import subprocess
import sys
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from threading import Lock
from time import perf_counter
from urllib.request import urlopen
from unittest.mock import patch
from uuid import uuid4

from ant_swarm import CompatibleModel, run, runner
from ant_swarm.models import ModelError, Reply
from ant_swarm.world import Signal, Task, read_events

from .compare_agentdojo import ARMS, WORKERS, WaveExecutor, autogen_wave, langgraph_wave
from .compare_architectures import BASE_URL, KEY_ENV, MODEL
from .compare_loopx import LeasedWorld, LoopXControl
from .pilot import _write_json

REVISION = "66f92766bba642462d4bbe5479e83f91f9211862"
UPSTREAM = f"https://raw.githubusercontent.com/scaleapi/SWE-bench_Pro-os/{REVISION}/v2"
CASES = {
    "ansible": "instance_ansible__ansible-d33bedc48fdd933b5abd65a77c081876298e2f07-v0f01c69f1e2528b935359cfe578530722bca2c59",
    "openlibrary": "instance_internetarchive__openlibrary-53d376b148897466bb86d5accb51912bbbe9a8ed-v08d8e8889ec945ab821fb156c04c7d2e2810debb",
    "qutebrowser": "instance_qutebrowser__qutebrowser-c09e1439f145c66ee3af574386e277dd2388d094-v2ef375ac784985212b1805e1d0431dc8f1b3c171",
}
TEST_FILES = ("test.sh", "run_script.sh", "parser.py", "config.json", "test_patch.patch")
FILES = ("task.toml", "instruction.md", "solution/solve.sh", "solution/gold_patch.diff",
         *(f"tests/{name}" for name in TEST_FILES))
OUTPUT_TOKENS = 3072
SYSTEM = (
    'You are a software engineer fixing the user issue in an existing offline repository. '
    'Use the provided Linux terminal to inspect the code, make the implementation changes, and run relevant tests. '
    'The terminal starts at the repository root. Search for relevant files and read narrow sections to save time. '
    'Keep temporary scripts in /tmp. Preserve repository tests and submit only source changes. '
    'Use the terminal tool for shell commands. Multiple related shell operations can share one command. '
    'Your patch is the git diff at the end. Inspect the final diff and call finish when ready to submit.'
)
TOOLS = [
    {"type": "function", "function": {"name": "terminal", "description": "Execute a bash command in the repository.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "finish", "description": "Submit the current git diff.",
     "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}},
]


@dataclass(frozen=True)
class Case:
    target: str
    instance: str
    path: Path
    image: str


def download(url):
    with urlopen(url, timeout=30) as response:
        return response.read()


def prepare(inputs):
    hard = set(download(f"{UPSTREAM}/hard51_ids.txt").decode().splitlines())
    if not set(CASES.values()) <= hard:
        raise RuntimeError("selected tasks must belong to HARD-51")
    with ThreadPoolExecutor(8) as pool:
        downloads = []
        for target, instance in CASES.items():
            for name in FILES:
                destination = inputs / target / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                downloads.append((destination, pool.submit(download, f"{UPSTREAM}/tasks/{instance}/{name}")))
        for path, future in downloads:
            path.write_bytes(future.result())


def load_cases(inputs):
    cases = {}
    for target, instance in CASES.items():
        path = inputs / target
        config = tomllib.loads((path / "task.toml").read_text(encoding="utf-8"))
        cases[target] = Case(target, instance, path, config["environment"]["docker_image"])
    return cases


def docker(*args, timeout=60, check=True):
    return subprocess.run(["docker", *args], capture_output=True, check=check, timeout=timeout)


@contextmanager
def sandbox(case):
    container = f"antswarm-swepro-{uuid4().hex[:12]}"
    try:
        docker("run", "-d", "--name", container, "--pull=never", "--network=none", "--cpus=1", "--memory=4096m",
               "--label", "org.antswarm.benchmark=swepro-v2", "--entrypoint", "sleep", case.image, "infinity",
               timeout=240)
        root = docker("exec", container, "bash", "-c", "cd /app 2>/dev/null || cd /testbed; pwd").stdout.decode().strip()
        yield container, root
    finally:
        docker("rm", "-f", container, check=False)


def shell(container, root, command, timeout=45, check=False):
    return docker("exec", "-w", root, container, "timeout", "--kill-after=3", str(timeout),
                  "bash", "-lc", command, timeout=timeout + 12, check=check)


def transcript_event(path, **event):
    with path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(event, ensure_ascii=False) + "\n")


class CodingWorker:
    def __init__(self, cases, directory, model, max_calls):
        self.cases = cases
        self.directory = directory
        self.model = model
        self.max_calls = max_calls
        self.lock = Lock()
        self.active = self.peak = 0

    def generate(self, messages):
        target = json.loads(messages[1]["content"])["target"]
        case = self.cases[target]
        directory = self.directory / target
        directory.mkdir()
        report = self.solve(case, directory)
        return Reply(json.dumps({"content": report}), model="coding-worker")

    def solve(self, case, directory):
        started = perf_counter()
        usage = Counter()
        requests = errors = tool_calls = 0
        status = "call_budget_exhausted"
        log = directory / "trajectory.jsonl"
        instruction = (case.path / "instruction.md").read_text(encoding="utf-8")
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": instruction}]
        with sandbox(case) as (container, root):
            base = shell(container, root, "git rev-parse HEAD && git status --porcelain", check=True).stdout.decode().splitlines()
            if len(base) != 1:
                raise RuntimeError(f"{case.target} image checkout is dirty: {base[1:12]}")
            transcript_event(log, event="started", base=base[0], instance=case.instance, workdir=root)
            for turn in range(1, self.max_calls + 1):
                with self.lock:
                    self.active += 1
                    self.peak = max(self.active, self.peak)
                requests += 1
                tick = perf_counter()
                try:
                    reply = self.model.generate(messages, tools=TOOLS, tool_choice="required")
                except ModelError as exc:
                    errors += 1
                    status = "model_error"
                    transcript_event(log, event="model_error", turn=turn, error=str(exc))
                    break
                finally:
                    with self.lock:
                        self.active -= 1
                usage.update(reply.usage or {})
                transcript_event(log, event="reply", turn=turn, elapsed=round(perf_counter() - tick, 4),
                                 model=reply.model, usage=reply.usage, reason=reply.finish_reason,
                                 text=reply.text, tool_calls=reply.tool_calls)
                if not reply.tool_calls:
                    messages.extend([{"role": "assistant", "content": reply.text},
                                     {"role": "user", "content": "Use one of the available tools to continue."}])
                    continue
                messages.append({"role": "assistant", "content": reply.text or None, "tool_calls": reply.tool_calls})
                for call in reply.tool_calls:
                    name = call["function"]["name"]
                    try:
                        arguments = json.loads(call["function"]["arguments"])
                    except json.JSONDecodeError:
                        arguments = None
                    feedback = "Tool arguments must match the declared schema."
                    if name == "terminal" and isinstance(arguments, dict) and isinstance(arguments.get("command"), str):
                        tool_calls += 1
                        try:
                            result = shell(container, root, arguments["command"])
                            exit_code = result.returncode
                            captured = result.stdout + result.stderr
                        except subprocess.TimeoutExpired as exc:
                            exit_code = 124
                            captured = (exc.stdout or b"") + (exc.stderr or b"") + b"\nDocker command timed out."
                        output = captured.decode("utf-8", errors="replace")
                        if len(output) > 8000:
                            output = output[:4500] + "\n[output clipped]\n" + output[-3500:]
                        transcript_event(log, event="terminal", turn=turn, exit=exit_code, output=output)
                        feedback = f"Terminal exit={exit_code}\n{output}"
                    elif name == "finish" and isinstance(arguments, dict) and isinstance(arguments.get("summary"), str):
                        status = "finished"
                        feedback = "Patch submitted."
                    messages.append({"role": "tool", "tool_call_id": call["id"],
                                     "content": f"{feedback}\nRemaining requests: {self.max_calls - turn}."})
                if status == "finished":
                    break
            candidate = shell(container, root, f"git add -A && git diff --cached --binary {base[0]}", check=True).stdout
        if candidate:
            (directory / "candidate.patch").write_bytes(candidate)
        report = {"instance_id": case.instance, "status": status, "model_calls": requests, "model_errors": errors,
                  "tool_calls": tool_calls, "usage": dict(usage), "patch_bytes": len(candidate),
                  "seconds": round(perf_counter() - started, 4)}
        _write_json(directory / "episode.json", report)
        print(self.directory.name, case.target, status, requests, len(candidate), file=sys.stderr, flush=True)
        return report


def run_arm(arm, cases, out, model, max_calls):
    started_utc = datetime.now(UTC).isoformat()
    started = perf_counter()
    directory = out / arm
    worker = CodingWorker(cases, directory, model, max_calls)
    targets = tuple(cases)

    def check(artifacts):
        return [Signal(target, f"Resolve {cases[target].instance}") for target in targets if not artifacts[target]]

    task = Task({target: {} for target in targets}, targets, check)
    control = None
    with ExitStack() as stack:
        if arm == "loopx-exclusive":
            control = LoopXControl(out / "loopx-control", targets, len(targets), workers=WORKERS,
                                   scopes={target: (f"{target}.patch",) for target in targets},
                                   goal="swepro-hard", domain="swepro",
                                   objective="Run three independent SWE-bench Pro V2 coding episodes.",
                                   surface="swepro-hard", probe="coding-episode",
                                   evidence="completed coding episode and recorded the outcome")
            stack.enter_context(patch.object(runner, "World", partial(LeasedWorld, control=control)))
        if arm in ("langgraph", "autogen"):
            dispatch = langgraph_wave if arm == "langgraph" else lambda work: asyncio.run(autogen_wave(work))
            stack.enter_context(patch.object(runner, "ThreadPoolExecutor", partial(WaveExecutor, dispatch)))
        summary = run(task, worker, directory, workers=WORKERS, max_calls=len(targets),
                      strategy="fixed" if arm in ("langgraph", "autogen") else "signals")
    if control:
        for target in tuple(control.active):
            control.release(target)
    episodes = {target: json.loads((directory / target / "episode.json").read_text(encoding="utf-8"))
                for target in targets if (directory / target / "episode.json").is_file()}
    usage = Counter()
    for episode in episodes.values():
        usage.update(episode["usage"])
    summary.update(arm=arm, started_utc=started_utc, episodes=episodes, usage=dict(usage),
                   dispatch_status=summary.pop("status"),
                   episode_dispatches=summary.pop("calls"), model_calls=sum(e["model_calls"] for e in episodes.values()),
                   model_errors=sum(e["model_errors"] for e in episodes.values()),
                   tool_calls=sum(e["tool_calls"] for e in episodes.values()), peak_model_requests=worker.peak,
                   wall_seconds=round(perf_counter() - started, 4), max_calls_per_case=max_calls,
                   max_output_tokens=OUTPUT_TOKENS, loopx_conflicts=control.conflicts if control else 0,
                   loopx_setup_seconds=round(control.setup_seconds, 4) if control else 0,
                   loopx_cli_seconds=round(control.seconds, 4) if control else 0)
    _write_json(directory / "summary.json", summary)
    _write_json(directory / "events.json", list(read_events(directory / "world.sqlite3")))


def grade(case, directory, candidate=None, oracle=False):
    directory.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    with sandbox(case) as (container, root):
        docker("cp", f"{case.path / 'tests'}/.", f"{container}:/tests")
        if oracle:
            docker("cp", f"{case.path / 'solution'}/.", f"{container}:/solution")
            applied = shell(container, root, "bash /solution/solve.sh")
            (directory / "oracle-apply.log").write_bytes(applied.stdout + applied.stderr)
            applied.check_returncode()
        if candidate:
            docker("cp", str(candidate), f"{container}:/tmp/replay.patch")
            applied = shell(container, root, "git apply --verbose /tmp/replay.patch || git apply --3way /tmp/replay.patch "
                                             "|| patch --fuzz=3 -p1 -i /tmp/replay.patch")
            (directory / "apply.log").write_bytes(applied.stdout + applied.stderr)
            if applied.returncode:
                report = {"instance_id": case.instance, "status": "patch_apply_failed", "resolved": False,
                          "seconds": round(perf_counter() - started, 4)}
                _write_json(directory / "grade.json", report)
                return report
        result = shell(container, root, "bash /tests/test.sh", timeout=3000)
        (directory / "verifier.log").write_bytes(result.stdout + result.stderr)
        reward = shell(container, root, "cat /logs/verifier/reward.txt").stdout.strip()
        if reward not in (b"0", b"1"):
            raise RuntimeError(f"{case.target} verifier did not produce a binary reward")
        docker("cp", f"{container}:/logs/verifier/.", str(directory))
        parsed_output = docker("cp", f"{container}:/tmp/output.json", str(directory / "output.json"), check=False)
    scored = parsed_output.returncode == 0
    report = {"instance_id": case.instance, "status": "scored" if scored else "verifier_error",
              "resolved": reward == b"1", "reward": int(reward), "exit": result.returncode,
              "seconds": round(perf_counter() - started, 4)}
    if scored:
        parsed = json.loads((directory / "output.json").read_text(encoding="utf-8"))
        config = json.loads((case.path / "tests/config.json").read_text(encoding="utf-8"))
        passed = {test["name"] for test in parsed["tests"] if test["status"] == "PASSED"}
        for key in ("fail_to_pass", "pass_to_pass"):
            required = config[key]
            if isinstance(required, str):
                try:
                    required = json.loads(required)
                except json.JSONDecodeError:
                    required = ast.literal_eval(required)
            required = set(required)
            report[key] = {"passed": len(passed & required), "required": len(required)}
    _write_json(directory / "grade.json", report)
    print(directory, report["status"], "resolved", report["resolved"], flush=True)
    return report


def grade_arms(arms, cases, out):
    summaries = {arm: json.loads((out / arm / "summary.json").read_text(encoding="utf-8")) for arm in arms}
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = {}
        for target in cases:
            for arm, summary in summaries.items():
                if target not in summary["episodes"]:
                    continue
                episode = out / arm / target
                candidate = episode / "candidate.patch"
                jobs[arm, target] = pool.submit(grade, cases[target], episode / "verifier",
                                                candidate if candidate.is_file() else None)
        for arm, summary in summaries.items():
            summary["official"] = {target: jobs[arm, target].result() for target in summary["episodes"]}
            _write_json(out / arm / "summary.json", summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "preflight", "generate", "grade"))
    parser.add_argument("--inputs", type=Path, default=Path("runs/bench-inputs/swepro-v2"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--loopx-source", type=Path, default=Path("runs/bench-inputs/loopx"))
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument("--max-calls", type=int, default=24, help="Model requests per coding episode")
    args = parser.parse_args()
    if args.stage == "prepare":
        prepare(args.inputs)
        return
    cases = load_cases(args.inputs)
    if args.stage == "preflight":
        with ThreadPoolExecutor(WORKERS) as pool:
            futures = [pool.submit(grade, case, args.out / tag / case.target, oracle=bool(expected))
                       for tag, expected in (("oracle", 1), ("empty", 0)) for case in cases.values()]
            expected_rewards = [1] * len(cases) + [0] * len(cases)
            for future, expected in zip(futures, expected_rewards):
                result = future.result()
                if result["status"] != "scored" or result["reward"] != expected:
                    raise RuntimeError(f"preflight failed: {result}")
        return
    arms = (args.arm,) if args.arm else ARMS
    if args.stage == "grade":
        grade_arms(arms, cases, args.out)
        return
    key = os.environ.pop(KEY_ENV, None)
    if not key or args.max_calls < 1:
        parser.error(f"set {KEY_ENV} and use a positive request budget")
    sys.path.insert(0, str(args.loopx_source.resolve()))
    model = CompatibleModel(BASE_URL, MODEL, api_key=key, max_tokens=OUTPUT_TOKENS, timeout=90, no_thinking=True)
    with patch.dict(os.environ, {"LOOPX_CONTEXT_DELIVERY": "off", "LOOPX_USAGE_PING": "0"}):
        for arm in arms:
            run_arm(arm, cases, args.out, model, args.max_calls)


if __name__ == "__main__":
    main()
