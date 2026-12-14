"""Run the adaptive holdout with Codex decisions, separate from the DeepSeek panels."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import inspect

from ant_swarm import run_colony
from ant_swarm.codex_model import CodexModel
from . import coordination_fixtures as suite
from .coordination_terminal import terminal
from .run_coordination import checks, LIMIT, QUANTUM, plan
from .usable_agents import OUTPUT, docker, write_json

LABEL = "codex-sol-adaptive"


def run_one(job, *, quantum):
    name, case = job
    path = OUTPUT / LABEL / name
    if not (path / "episode.json").exists():
        if path.exists():
            raise RuntimeError("Inspect partial run before resuming: " + name)
        state = suite.start(LABEL, name, case)
        model = CodexModel()
        with terminal(state["container"], case["terminal_timeout"]) as execute:
            report = run_colony(case["instruction"], model, execute, lambda: checks(case, execute, "adaptive"),
                                path, system=case["system"], workers=3, max_calls=LIMIT, quantum=quantum,
                                coordination="adaptive", wall_seconds=900)
        report.update(requested_model=model.model, arm="adaptive")
        write_json(path / "episode.json", report)
    if not (path / "grade.json").exists():
        suite.grade(LABEL, name, case)
    result = suite.read(path / "episode.json")
    print(name, result["status"], result["calls"], flush=True)
    return result["status"]


def run(protocol_path, limit, short_code=False):
    protocol = suite.read(protocol_path)
    tasks = suite.holdout()
    assert protocol["panel"] == "holdout" and protocol["repeat"] == 1
    images = list(protocol["images"])
    actual = docker("image", "inspect", "--format", "{{.Id}}", *images).stdout.decode().splitlines()
    assert dict(zip(images, actual, strict=True)) == protocol["images"]
    for name, case in tasks.items():
        meta = protocol["cases"][name]
        for key in ("instruction", "system"):
            assert sha256(case[key].encode()).hexdigest() == meta[key + "_sha256"]
        assert case["revision"] == meta["revision"]
    order = [name for wave in plan(tasks, 2) for arm, name in wave if arm == "adaptive"]
    order = order[28:] + order[:28]
    quantum = 1 if short_code else QUANTUM
    if short_code:
        order = [name for name in order if tasks[name]["benchmark"] == "bigcodebench-hard"]
    model = CodexModel()
    version = subprocess.check_output([model.executable, "--version"], text=True).strip()
    print(version, model.model, len(order), flush=True)
    config = dict(model=model.model, cli=version, reasoning="low", max_calls=LIMIT, workers=3,
                  quantum=quantum, case_order=order, reference_protocol=sha256(protocol_path.read_bytes()).hexdigest(),
                  adapter=sha256(Path(inspect.getfile(CodexModel)).read_bytes()).hexdigest(),
                  runner=sha256(Path(__file__).read_bytes()).hexdigest())
    path = OUTPUT / "sol-protocol.json"
    if path.exists():
        assert suite.read(path) == config
    else:
        write_json(path, config)
    remaining = [(n, tasks[n]) for n in order[:limit] if not (OUTPUT / LABEL / n / "grade.json").exists()]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for i in range(0, len(remaining), 3):
            statuses = list(pool.map(lambda job: run_one(job, quantum=quantum), remaining[i:i + 3]))
            if "model_error" in statuses:
                raise RuntimeError("Codex decision failed. Inspect error codes before continuing.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("protocol", type=Path)
    parser.add_argument("--limit", type=int, default=42)
    parser.add_argument("--short-code", action="store_true", help="Separate BigCodeBench trial with quantum=1")
    args = parser.parse_args()
    run(args.protocol, args.limit, args.short_code)
