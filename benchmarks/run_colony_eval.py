"""Fresh five-arm, 48-case comparison with one shared36 request budget per task."""

import argparse
import hashlib
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from time import perf_counter

from . import colony_suite as suite, colony_executor, loopx_matched, matched_executor_dec05 as old
from .usable_agents import OUTPUT, ROOT, docker, write_json

ARMS = ["ant-signals", "ant-checked", "ant-colony", "loopx-matched", "mini-swe-native"]
DOMAINS = ["bird-sql-mini-dev", "infiagent-dabench", "bigcodebench-hard", "alfworld", "scienceworld",
           "appworld", "intercode-ctf", "swe-bench-multilingual"]
MINI = ROOT / "runs/bench-inputs/mini-native-env/Scripts/python.exe"


def child(name):
    from .further_mini import run
    run(name, suite=suite)


def native(name):
    log = OUTPUT / "native-logs" / (name + ".log")
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as stream:
        subprocess.run([str(MINI), "-u", "-m", "benchmarks.run_colony_eval", "child", "--case", name],
                       cwd=ROOT, env=dict(os.environ), stdout=stream, stderr=subprocess.STDOUT, check=True)


def freeze():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    paths = ["ant_swarm/colony.py", "ant_swarm/models.py", "ant_swarm/world.py", "ant_swarm/runner.py",
             "benchmarks/colony_public_checks.py", "benchmarks/colony_executor.py", "benchmarks/colony_suite.py",
             "benchmarks/colony_gateway.py", "benchmarks/run_colony_eval.py", "benchmarks/matched_executor_dec05.py",
             "benchmarks/loopx_matched.py", "benchmarks/further_mini.py", "benchmarks/dec05_gateway.py",
             "benchmarks/dec05_suite.py", "benchmarks/further_suite.py", "benchmarks/expanded_suite.py",
             "benchmarks/cross_domain.py", "runs/bench-inputs/further-eval/cases.json",
             "runs/bench-inputs/dec05-eval/cases.json", "runs/bench-inputs/dec05-eval/candidate-images.json",
             "runs/bench-inputs/dec05-eval/grading-images.json"]
    images = {c["image"] for c in suite.cases().values()}
    image_ids = {image: docker("image", "inspect", "--format", "{{.Id}}", image).stdout.decode().strip() for image in images}
    protocol = dict(cases=sorted(suite.cases()), arms=ARMS, requests_per_task=36, max_output_tokens=3072,
                    max_workers=3, model="deepseek-flash", thinking="disabled", temperature="omitted", top_p="omitted",
                    repetitions=1, quantum_requests=4, environment_mutations="serialized per task",
                    candidate_images=image_ids, wall_seconds=900,
                    checks="visible contracts and worker-registered tests only; hidden judge runs after candidate",
                    source_sha256={p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths})
    path = OUTPUT / "protocol.json"
    if path.exists():
        assert json.loads(path.read_text()) == protocol, "Frozen protocol changed during evaluation"
    else:
        write_json(path, protocol)
    assert len(protocol["cases"]) == 48
    return protocol


def pipeline():
    freeze()
    plan = []
    for index, domain in enumerate(DOMAINS):
        names = sorted(n for n, c in suite.cases().items() if c["benchmark"] == domain)
        arms = ARMS[index % len(ARMS):] + ARMS[:index % len(ARMS)]
        plan.extend(dict(arm=arm, domain=domain, names=names) for arm in arms)
    write_json(OUTPUT / "plan.json", plan)
    for index, cohort in enumerate(plan):
        arm, domain, names = cohort["arm"], cohort["domain"], cohort["names"]
        summary_path = OUTPUT / "campaigns" / (domain + "-" + arm) / "summary.json"
        if summary_path.exists():
            continue
        candidate_seconds = grade_seconds = 0.0
        for offset in range(0, len(names), 3):
            batch = names[offset:offset + 3]
            if all((OUTPUT / arm / name / "grade.json").exists() for name in batch):
                continue
            if any((OUTPUT / arm / name).exists() for name in batch):
                raise FileExistsError(f"Partly started batch requires inspection: {arm}/{batch}")
            write_json(OUTPUT / "progress.json", dict(cohort=index + 1, cohorts=len(plan), arm=arm, domain=domain,
                                                       batch=batch, utc=datetime.now(UTC).isoformat()))
            print("CANDIDATES", index + 1, domain, arm, batch, flush=True)
            began = perf_counter()
            if arm == "ant-signals":
                old.ant(batch, suite=suite)
            elif arm == "loopx-matched":
                loopx_matched.run(batch, suite=suite, label=f"colony-{domain}-{offset}", worker_function=old.episode)
            else:
                with ThreadPoolExecutor(3) as pool:
                    list(pool.map(native if arm == "mini-swe-native" else lambda name: colony_executor.episode(arm, name), batch))
            candidate_seconds += perf_counter() - began
            began = perf_counter()
            for name in batch:
                suite.grade(arm, name)
            grade_seconds += perf_counter() - began
        grades = [json.loads((OUTPUT / arm / name / "grade.json").read_text()) for name in names]
        write_json(summary_path, dict(arm=arm, domain=domain, cases=names, scored=len(grades),
                                      resolved=sum(g["resolved"] for g in grades),
                                      candidate_campaign_wall_seconds=round(candidate_seconds, 4),
                                      grading_seconds=round(grade_seconds, 4)))
        print("COHORT SCORED", domain, arm, sum(g["resolved"] for g in grades), flush=True)
    freeze()
    from .summarize_colony_eval import summarize
    summarize()
    write_json(OUTPUT / "progress.json", dict(phase="complete", utc=datetime.now(UTC).isoformat()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("pipeline", "child", "freeze", "summarize"))
    parser.add_argument("--case")
    args = parser.parse_args()
    if args.mode == "child":
        child(args.case)
    elif args.mode == "pipeline":
        pipeline()
    elif args.mode == "freeze":
        freeze()
    else:
        from .summarize_colony_eval import summarize
        summarize()
