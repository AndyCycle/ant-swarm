"""Run matched controls, fill Aider's interactive coverage and add two domains."""

import argparse
import os
import subprocess
import time
from datetime import UTC, datetime
from time import perf_counter

from . import further_suite as suite
from . import loopx_matched, matched_executor
from .usable_agents import OUTPUT, ROOT, write_json

MINI = ROOT / "runs/bench-inputs/mini-native-env/Scripts/python.exe"
AIDER = ROOT / "runs/bench-inputs/aider-native-env/Scripts/python.exe"
BENCHMARKS = ("infiagent-dabench", "bigcodebench-hard", "bird-sql-mini-dev", "alfworld", "scienceworld", "appworld")


def cohort(arm, names, label):
    directory = OUTPUT / "campaigns" / (label + "-" + arm)
    started = perf_counter()
    if arm == "ant-signals":
        matched_executor.ant(names, suite=suite)
    elif arm == "loopx-matched":
        loopx_matched.run(names, suite=suite, label=label)
    else:
        from . import aider_controller, further_mini
        for name in names:
            (aider_controller.run if arm == "aider-interactive" else further_mini.run)(name, suite=suite)
    candidate_seconds = perf_counter() - started
    grades = {}
    grade_seconds = {}
    for name in names:
        began = perf_counter()
        grades[name] = suite.grade(arm, name)
        grade_seconds[name] = round(perf_counter() - began, 4)
    report = {"arm": arm, "cases": names, "candidate_campaign_wall_seconds": round(candidate_seconds, 4),
              "grade_seconds_by_case": grade_seconds, "campaign_including_grade_seconds": round(perf_counter() - started, 4),
              "resolved": sum(g["reward"] for g in grades.values()), "scored": len(grades)}
    write_json(directory / "summary.json", report)
    print("COHORT COMPLETE", label, arm, report, flush=True)
    return report


def invoke_native(arm, names, label):
    executable = AIDER if arm == "aider-interactive" else MINI
    command = [str(executable), "-u", "-m", "benchmarks.run_further", "cohort", "--arm", arm, "--label", label]
    for name in names:
        command.extend(["--case", name])
    log = OUTPUT / "campaigns" / (label + "-" + arm) / "console.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as stream:
        subprocess.run(command, cwd=ROOT, env=dict(os.environ), stdout=stream, stderr=subprocess.STDOUT, check=True)


def pipeline(not_before):
    catalog = suite.cases()
    legacy = sorted(n for n in catalog if n.startswith("legacy-alfworld-"))
    missing = sorted(n for n in catalog if n.startswith("expanded-alfworld-"))
    plan = [("aider-interactive", missing, "aider-completion-old24"),
            ("aider-interactive", legacy, "aider-completion-legacy3")]
    for index, benchmark in enumerate(BENCHMARKS):
        names = sorted(n for n, c in catalog.items() if c["benchmark"] == benchmark and n not in legacy)
        order = ("loopx-matched", "ant-signals") if index % 2 == 0 else ("ant-signals", "loopx-matched")
        label = "matched-" + benchmark
        plan.extend((arm, names, label) for arm in order)
        if benchmark in ("scienceworld", "appworld"):
            plan.extend((arm, names, label) for arm in ("mini-swe-native", "aider-interactive"))
    write_json(OUTPUT / "actual-campaign-plan.json", [{"arm": a, "cases": n, "label": label} for a, n, label in plan])
    while (remaining := (not_before - datetime.now(UTC)).total_seconds()) > 0:
        write_json(OUTPUT / "progress.json", {"phase": "waiting_for_offpeak", "not_before": not_before.isoformat(),
                   "utc": datetime.now(UTC).isoformat(), "provider_requests_started": False})
        time.sleep(min(30, remaining))
    for index, (arm, names, label) in enumerate(plan, 1):
        write_json(OUTPUT / "progress.json", {"phase": "running", "cohort": index, "cohorts": len(plan),
                   "arm": arm, "label": label, "cases": names, "utc": datetime.now(UTC).isoformat()})
        print("START COHORT", index, arm, label, flush=True)
        if arm in ("aider-interactive", "mini-swe-native"):
            invoke_native(arm, names, label)
        else:
            cohort(arm, names, label)
    write_json(OUTPUT / "progress.json", {"phase": "native_complete", "utc": datetime.now(UTC).isoformat()})
    print("ALL105 DEEPSEEK CANDIDATES COMPLETED", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("pipeline", "cohort"))
    parser.add_argument("--not-before", default="2026-12-02T12:00:00+08:00")
    parser.add_argument("--arm", choices=("ant-signals", "loopx-matched", "mini-swe-native", "aider-interactive"))
    parser.add_argument("--case", action="append")
    parser.add_argument("--label")
    args = parser.parse_args()
    if args.mode == "pipeline":
        pipeline(datetime.fromisoformat(args.not_before))
    else:
        cohort(args.arm, args.case, args.label)
