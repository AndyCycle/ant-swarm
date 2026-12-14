"""Fresh paired comparisons. Requires preflighted local fixtures and a new output root."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from getpass import getpass
from hashlib import sha256
import json
import os
from time import perf_counter

from ant_swarm import CompatibleModel, run_colony
from . import coordination_fixtures as suite
from .colony_public_checks import public_checks
from .coordination_models import Recorder, peak
from .coordination_terminal import terminal
from .usable_agents import ROOT, OUTPUT, docker, write_json

ARMS = ("legacy", "solo", "checks", "notes", "traces", "adaptive")
QUANTUM = 4
LIMIT = 36
MODEL = "deepseek-flash"
SOURCES = (
    "ant_swarm/colony.py", "ant_swarm/models.py", "ant_swarm/traces.py",
    "benchmarks/coordination_models.py", "benchmarks/coordination_fixtures.py",
    "benchmarks/coordination_science.py", "benchmarks/coordination_terminal.py", "benchmarks/run_coordination.py",
    "benchmarks/colony_public_checks.py", "benchmarks/usable_agents.py",
    "benchmarks/colony_suite.py", "benchmarks/expanded_suite.py", "benchmarks/expanded_static.py",
    "benchmarks/expanded_sql.py", "benchmarks/further_suite.py", "benchmarks/cross_domain.py",
    "benchmarks/dec05_suite.py", "benchmarks/dec05_swe_grade.py",
)


def plan(cases, repeat):
    """Each task gets each arm once. Balance run order within six-task blocks."""
    waves = []
    for domain in sorted({c["benchmark"] for c in cases.values()}, key=suite.rank):
        names = sorted((n for n, c in cases.items() if c["benchmark"] == domain), key=suite.rank)
        assert len(names) % len(ARMS) == 0
        for offset in range(0, len(names), len(ARMS)):
            block = names[offset:offset + len(ARMS)]
            for wave in range(len(ARMS)):
                step = wave if repeat == 1 else len(ARMS) - wave - 1
                waves.append([(ARMS[(i + step) % len(ARMS)], name) for i, name in enumerate(block)])
    return waves


def freeze(cases, panel, repeat):
    assert len(cases) == 42
    identity = f"{panel}-{repeat}"
    source = {p: sha256((ROOT / p).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in SOURCES}
    images = sorted({c[key] for c in cases.values() for key in ("image", "backend_image", "grading_image") if key in c})
    digests = docker("image", "inspect", "--format", "{{.Id}}", *images).stdout.decode().splitlines()
    image_ids = dict(zip(images, digests, strict=True))
    data = {
        "panel": panel, "repeat": repeat, "arms": list(ARMS), "model": MODEL, "thinking": "disabled",
        "max_output_tokens": 3072, "max_requests": LIMIT, "quantum": QUANTUM,
        "concurrency": 3, "wall_seconds": 900, "source": source, "images": image_ids,
        "cases": {n: {"benchmark": c["benchmark"], "task_id": c["task_id"], "revision": c["revision"],
                      "instruction_sha256": sha256(c["instruction"].encode()).hexdigest(),
                      "system_sha256": sha256(c["system"].encode()).hexdigest(),
                      "image_id": image_ids[c["image"]],
                      "backend_image_id": image_ids.get(c.get("backend_image"))} for n, c in cases.items()},
        "waves": plan(cases, repeat),
    }
    path = OUTPUT / (identity + "-protocol.json")
    if path.exists():
        if suite.read(path) != json.loads(json.dumps(data)):
            raise RuntimeError("Protocol, code, inputs or images changed after freeze")
    else:
        write_json(path, data)
    return data


def checks(case, execute_command, strategy):
    records = public_checks(case, execute_command)
    if strategy != "legacy":
        for record in records:
            if record["name"] == "public-task-state":
                # In all three native simulators done is irreversible, including failure.
                record["closed"] = json.loads(record["output"])["observation"]["done"]
    return records


def run_one(arm, name, case, identity, key):
    label = f"{identity}-{arm}"
    directory = OUTPUT / label / name
    if (directory / "grade.json").exists():
        return
    if (directory / "episode.json").exists():
        suite.grade(label, name, case)
        return
    if directory.exists():
        raise FileExistsError(f"Inspect partial run before resuming: {label}/{name}")
    started = perf_counter()
    state = suite.start(label, name, case)
    setup = perf_counter() - started
    model = CompatibleModel("https://api.deepseek.com", MODEL, api_key=key,
                            max_tokens=3072, timeout=100, no_thinking=True)
    recorder = Recorder(model, directory, arm, QUANTUM)
    strategy = arm if arm in ("adaptive", "legacy") else "traces"

    with terminal(state["container"], case["terminal_timeout"]) as execute:
        report = run_colony(case["instruction"], recorder, execute, lambda: checks(case, execute, strategy),
                            directory, system=case["system"], workers=1 if arm == "solo" else 3,
                            max_calls=LIMIT, quantum=QUANTUM, coordination=strategy)
    report.update(arm=arm, fixture_setup_seconds=round(setup, 4), case_wall_seconds=round(perf_counter() - started, 4))
    write_json(directory / "episode.json", report)
    suite.grade(label, name, case)
    print("GRADED", label, name, report["status"], report["calls"], flush=True)


def cost(directory):
    return sum(json.loads(line).get("estimated_yuan", 0) for line in
               (directory / "requests.jsonl").read_text(encoding="utf-8").splitlines())


def run(args):
    if "ANT_SWARM_EVAL_OUTPUT" not in os.environ:
        raise RuntimeError("Set ANT_SWARM_EVAL_OUTPUT to a dedicated directory before running")
    panels = [("development", 1), ("holdout", 1), ("holdout", 2)]
    if args.panel:
        panels = [(args.panel, args.repeat)]
    jobs = []
    for panel, repeat in panels:
        cases = suite.development() if panel == "development" else suite.holdout()
        protocol = freeze(cases, panel, repeat)
        identity = f"{panel}-{repeat}"
        for wave in protocol["waves"]:
            todo = [(arm, name, cases[name], identity) for arm, name in wave
                    if not (OUTPUT / f"{identity}-{arm}" / name / "grade.json").exists()]
            if todo:
                jobs.append(todo)
    print(f"Frozen {len(panels)} panels. Remaining waves: {len(jobs)}.", flush=True)
    if args.freeze or not jobs:
        return
    key = os.environ.pop("DEEPSEEK_API_KEY", None) or getpass("DeepSeek API key (hidden): ")
    spent = sum(cost(p.parent) for p in OUTPUT.glob("*/*/requests.jsonl"))
    with ThreadPoolExecutor(max_workers=3) as pool:
        for index, jobs_in_wave in enumerate(jobs, 1):
            if args.waves and index > args.waves:
                break
            if spent >= args.stop_yuan or peak(datetime.now(UTC)):
                raise RuntimeError("Stopped before starting another wave: cost threshold or peak period")
            print("START", index, "/", len(jobs), jobs_in_wave[0][3], "estimated CNY", round(spent, 5), flush=True)
            futures = [pool.submit(run_one, *job, key) for job in jobs_in_wave]
            for f in futures:
                f.result()
            errors = []
            for arm, name, _, identity in jobs_in_wave:
                directory = OUTPUT / f"{identity}-{arm}" / name
                spent += cost(directory)
                if suite.read(directory / "episode.json")["status"] == "model_error":
                    errors.append((arm, name))
            write_json(OUTPUT / "progress.json", dict(last_wave=index, waves=len(jobs), estimated_yuan=spent,
                                                      utc=datetime.now(UTC).isoformat(), errors=errors))
            if len(errors) > 1:
                raise RuntimeError("Multiple provider errors in a wave. Inspect before continuing.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true", help="Write protocols without making model calls")
    parser.add_argument("--panel", choices=("development", "holdout"))
    parser.add_argument("--repeat", type=int, choices=(1, 2), default=1)
    parser.add_argument("--waves", type=int)
    parser.add_argument("--stop-yuan", type=float, default=25,
                        help="Stop before another six-case wave once recorded usage reaches this estimate")
    run(parser.parse_args())
