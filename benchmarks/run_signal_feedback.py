"""Paired public review. Original grading is a separate, later phase."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import hashlib
import json
from pathlib import Path
import subprocess

from ant_swarm.codex_model import CodexModel
from ant_swarm.feedback import inspect_candidate, revise_candidate, run_feedback
from . import coordination_fixtures as suite
from .expanded_suite import IMAGE
from .signal_fixtures import panels
from .usable_agents import OUTPUT, docker, write_json

ARMS = ("blank", "note", "evidence")
DRIVER = """
import sys, json, subprocess, pathlib
data = json.load(sys.stdin)
for key in ('solution', 'probe'):
    pathlib.Path(key + '.py').write_text(data[key], encoding='utf8')
for command in [*data['checks'], 'python probe.py']:
    proc = subprocess.run(['timeout', '--kill-after=2', '40', 'bash', '-c', command], capture_output=True)
    if proc.returncode:
        break
print(json.dumps(dict(exit=proc.returncode, output=(proc.stdout+proc.stderr)[-2000:].decode('utf8','replace'))))
"""


def execute(source, probe, *, checks, image=IMAGE):
    cmd = ["docker", "run", "--rm", "-i", "--pull=never", "--network", "none", "--cpus=1",
           "--memory=3072m", "--pids-limit=256", "--workdir=/app", "--entrypoint=python", image, "-c", DRIVER]
    proc = subprocess.run(cmd, input=json.dumps(dict(solution=source, probe=probe, checks=checks)).encode(),
                          capture_output=True, timeout=75 + 42 * len(checks), check=True)
    return json.loads(proc.stdout)


def digest(source):
    return hashlib.sha256(source.encode()).hexdigest()


def jobs(archive):
    old, new = panels()
    for index, (name, case) in enumerate({**old, **new}.items()):
        path = archive / name if name in old else OUTPUT / "draft" / name
        file = path / "candidate-files" / "solution.py" if name in old else path / "solution.py"
        source = file.read_bytes().decode("utf8")
        summary = suite.read(path / "colony-summary.json")
        if summary["calls"] + 2 > 36 or summary["status"] != "candidate_delivered":
            raise ValueError(name)
        yield index, name, case, path, source


def runner(path):
    checks = [r["command"] for r in suite.read(path / "colony-summary.json")["final_public_checks"]]
    return partial(execute, checks=checks)


def live(job):
    _, name, case, path, source = job
    if not name.startswith("extra-"):
        return
    target = OUTPUT / "feedback" / name / "live.json"
    if not target.exists():
        used = suite.read(path / "colony-summary.json")["calls"]
        result = run_feedback(case["instruction"], source, CodexModel(), runner(path), remaining=36 - used)
        write_json(target, dict(result, draft=digest(source)))
        print(name, result["calls"], result["status"], flush=True)


def compare(job):
    index, name, case, path, source = job
    root = OUTPUT / "feedback" / name
    task = case["instruction"]
    run = runner(path)
    record = root / "review.json"
    if not record.exists():
        review = inspect_candidate(task, source, CodexModel(), run, include_note=True)
        write_json(record, dict(review, draft=digest(source), task=digest(task)))
    review = suite.read(record)
    if review["draft"] != digest(source) or review["task"] != digest(task):
        raise ValueError("Stale review: " + name)
    offset = index % len(ARMS)
    for arm in ARMS[offset:] + ARMS[:offset]:
        target = root / (arm + ".json")
        if not target.exists():
            repair = revise_candidate(task, source, review, CodexModel(), run, arm=arm)
            write_json(target, repair)
            print(name, review["trigger"], arm, repair["status"], flush=True)


def grade(job):
    _, name, case, _, source = job
    root = OUTPUT / "feedback" / name
    candidates = {"initial": source, **{arm: suite.read(root / (arm + ".json"))["source"] for arm in ARMS}}
    if name.startswith("extra-"):
        actual = suite.read(root / "live.json")
        assert actual["draft"] == digest(source)
        candidates["live"] = actual["source"]
    results = {}
    for arm, code in candidates.items():
        key = digest(code)
        if key in results:
            continue
        label = "methods-" + arm
        record = OUTPUT / label / name / "grade.json"
        if record.exists():
            if (record.parent / "candidate-files" / "solution.py").read_bytes() != code.encode():
                raise ValueError("Stale grade: " + name)
            result = suite.read(record)
        else:
            file = root / "solution.py"
            file.write_bytes(code.encode())
            state = suite.start(label, name, case)
            docker("cp", str(file), state["container"] + ":/app/solution.py")
            result = suite.grade(label, name, case)
        results[key] = result
    write_json(root / "method-scores.json", results)


def validate_probe(job):
    """Post-hoc diagnostic only. No reference information goes back into the policy."""
    _, name, case, _, _ = job
    root = OUTPUT / "feedback" / name
    if not (root / "method-scores.json").exists():
        raise ValueError("Finish scoring before inspecting the probe")
    record = root / "diagnostic.json"
    if record.exists():
        return
    entries = suite.read(Path(case["private_dir"]) / "bigcodebench-hidden.json")
    row = next(r for r in entries.values() if r["task_id"] == case["task_id"])
    reference = row["complete_prompt"] + row["canonical_solution"]
    probe = suite.read(root / "review.json")["probe"]
    result = execute(reference, probe, checks=[])
    write_json(record, result)
    print(name, "reference probe exit", result["exit"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    phases = {"compare": compare, "live": live, "grade": grade, "diagnose": validate_probe}
    parser.add_argument("phase", choices=phases)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(phases[args.phase], jobs(args.archive)))
