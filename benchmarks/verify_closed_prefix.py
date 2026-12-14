"""Regrade native action prefixes ending at the first publicly observed irreversible state.

Only simulator actions are replayed, through the isolated task bridge. Neither shell
commands from the archive nor model requests are executed on the host.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import shlex

from . import coordination_fixtures as suite
from .coordination_models import yuan
from .coordination_terminal import terminal
from .usable_agents import OUTPUT, write_json
from .verify_legacy_coordination import replay


def rows(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]


def first_end(directory):
    calls = 0
    for event in rows(directory / "events.jsonl"):
        if event["event"] == "model_replied":
            calls += 1
        if event["event"] == "evidence" and event["kind"] == "public_check":
            check = event["payload"]
            if check["name"] == "public-task-state":
                observation = json.loads(check["output"])["observation"]
                if observation["done"]:
                    return calls, observation
    return None


def run_one(item):
    label, directory, case = item
    name = directory.name
    result = suite.read(directory / "grade.json")
    requests = rows(directory / "requests.jsonl")
    assert all(r["usage"] is not None for r in requests)
    assert len(requests) == suite.read(directory / "episode.json")["calls"]
    cutoff = first_end(directory)
    stop = cutoff[0] if cutoff else len(requests)
    controller = replay(directory, stop_at_end=True)
    assert not controller["different_request_indices"] and controller["calls"] == stop
    assert (controller["status"] == "environment_closed") == bool(cutoff)
    tail = requests[stop:]
    record = dict(source=label, case=name, benchmark=case["benchmark"], original_pass=bool(result["resolved"]),
                  first_public_end=stop if cutoff else None, requests=len(requests), tail_requests=len(tail),
                  replayed_controller_calls=controller["calls"], controller_status=controller["status"],
                  tokens=sum(r["usage"]["total_tokens"] for r in requests),
                  tail_tokens=sum(r["usage"]["total_tokens"] for r in tail),
                  estimated_yuan=round(sum(yuan(r["usage"], r["peak"]) for r in requests), 8),
                  tail_estimated_yuan=round(sum(yuan(r["usage"], r["peak"]) for r in tail), 8))
    if not cutoff:
        return record
    observed = cutoff[1]
    native = suite.read(directory / "environment-trajectory.json")
    final = native.get("public", native)
    assert final["done"] and native["steps"] == observed["steps"] == len(native["trace"])
    if case["benchmark"] == "alfworld":
        assert native["trace"][-1]["observation"] == observed["observation"]
    else:
        assert final == observed
    record["native_steps"] = observed["steps"]
    if not tail:
        return record

    prefix = [step["command"] for step in native["trace"][:observed["steps"]]]
    record["action_sha256"] = sha256(json.dumps(prefix, ensure_ascii=False).encode()).hexdigest()
    target = OUTPUT / label / name
    if not (target / "grade.json").is_file():
        state = suite.start(label, name, case)
        original = suite.read(directory / "environment.json")
        for key in ("image_id", "backend_image_id"):
            assert state.get(key) == original.get(key)
        with terminal(state["container"], case["terminal_timeout"]) as run:
            for action in prefix:
                reply = run("python environment.py " + shlex.quote(action))
                if reply["exit"]:
                    raise RuntimeError(f"Native action failed in {name}")
            after = run("python environment.py observe")
            assert after["exit"] == 0
            write_json(target / "replayed-state.json", json.loads(after["output"]))
        suite.grade(label, name, case)
    replayed = suite.read(target / "replayed-state.json")
    grade = suite.read(target / "grade.json")
    assert grade["task_id"] == result["task_id"]
    record.update(replay_pass=bool(grade["resolved"]), same_grade=result["resolved"] == grade["resolved"],
                  replay_done=bool(replayed["done"]), same_public_state=replayed == observed,
                  replay_steps=replayed["steps"])
    print("REPLAY", label, name, record["same_grade"], record["same_public_state"], flush=True)
    return record


def main(args):
    cases = suite.development()
    roots = {"previous-colony": args.previous / "ant-colony", "previous-solo": args.previous / "ant-checked",
             "current-legacy": args.current / "development-1-legacy"}
    jobs = [(label, root / name, case) for label, root in roots.items() for name, case in cases.items()
            if case["benchmark"] in ("appworld", "alfworld", "scienceworld")
            and not (label == "current-legacy" and case["benchmark"] == "alfworld")
            and (root / name / "grade.json").exists()]
    assert len(jobs) == 48
    with ThreadPoolExecutor(2) as pool:
        records = list(pool.map(run_one, jobs))
    totals = {}
    for label in [*roots, "all"]:
        group = [r for r in records if label == "all" or r["source"] == label]
        totals[label] = dict(episodes=len(group), observed_ends=sum(r["first_public_end"] is not None for r in group),
                             replays=sum(r["tail_requests"] > 0 for r in group),
                             matching_grades=sum(r.get("same_grade", False) for r in group),
                             matching_states=sum(r.get("same_public_state", False) for r in group))
        for key in ("requests", "tail_requests", "tokens", "tail_tokens", "estimated_yuan", "tail_estimated_yuan"):
            totals[label][key] = round(sum(r[key] for r in group), 8)
    write_json(args.out, dict(totals=totals, records=records))
    print(json.dumps(totals, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--current", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    main(parser.parse_args())
