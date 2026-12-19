"""Checkpoint identical requests within one case, accounting for each policy separately."""

import argparse
import ast
import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from time import monotonic

from ant_swarm.codex_model import CodexModel
from ant_swarm.council import propose, run_council
from ant_swarm.models import Reply
from ant_swarm.routing import Trails

from . import coordination_fixtures as fixtures
from .usable_agents import OUTPUT, docker, write_json


class Trace:
    def __init__(self, name):
        self.folder = OUTPUT / "samples" / name
        self.steps = []

    def generate(self, messages, *, tools):
        key = sha256(json.dumps([messages, tools], ensure_ascii=False).encode()).hexdigest()
        path = self.folder / (key + ".json")
        if not path.exists():
            model = CodexModel()
            start = monotonic()
            reply = model.generate(messages, tools=tools)
            write_json(
                path,
                dict(seconds=monotonic() - start, usage=reply.usage, calls=reply.tool_calls, model=reply.model),
            )
        row = json.loads(path.read_bytes())
        self.steps.append((key, row))
        return Reply("", row["usage"], row["model"], tool_calls=row["calls"])


def prepare(case):
    trace = Trace(case["name"])
    task = case["spec"]
    draft = propose(trace, task)
    sides = [None, draft]
    if int(case["name"].split("-")[-1]) % 2:
        sides.reverse()
    for previous in sides:
        propose(trace, task, challenge=True, previous=previous)
    print("proposals", case["name"], sum(r["usage"]["total_tokens"] for _, r in trace.steps), flush=True)


def public(case, answer):
    """No test results, gold SQL, target balances or optimum enter any prompt."""
    kind = case["kind"]
    if kind == "code":
        try:
            tree = ast.parse(answer)
            return dict(valid=any(isinstance(n, ast.FunctionDef) and n.name == "task_func" for n in tree.body))
        except SyntaxError as exc:
            return dict(valid=False, error=exc.msg)
    if kind == "sql":
        info = case["case"]
        db = Path(info["sql_fixture_root"]) / "original" / info["db_id"] / "database.sqlite"
        if not re.match(r"^(SELECT|WITH)\b", answer, re.IGNORECASE):
            return dict(valid=False)
        try:
            with sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True) as con:
                con.execute("EXPLAIN QUERY PLAN " + answer)
            return dict(valid=True)
        except sqlite3.Error as exc:
            return dict(valid=False, error=str(exc)[:180])
    if kind == "ledger":
        try:
            record = json.loads(answer)
            return dict(
                valid=isinstance(record, dict)
                and set(record) == set("ABCD")
                and all(type(v) is int for v in record.values())
            )
        except ValueError:
            return dict(valid=False)
    jobs = {r[0]: r[1:] for r in case["jobs"]}
    if sorted(answer) != sorted(jobs) or any(answer.index(i) > answer.index(j) for i, j in case["deps"]):
        return dict(valid=False)
    total = delay = 0
    for key in answer:
        duration, due, weight = jobs[key]
        total += duration
        delay += max(0, total - due) * weight
    return dict(valid=True, delay=delay)


ARMS = {
    "solo": dict(architecture="solo", autonomous=False),
    "swarm": dict(architecture="swarm", autonomous=False),
    "fixed": dict(dynamic=False, learn=False, autonomous=False),
    "no_cost": dict(dynamic=False),
    "no_trail": dict(learn=False),
    "no_auto": dict(autonomous=False),
    "full": {},
    "solo_auto": dict(architecture="solo"),
    "swarm_auto": dict(architecture="swarm"),
}


def compare(panel):
    memories = {k: Trails() for k in ARMS}
    for case in panel:
        name = case["name"]
        for arm, options in ARMS.items():
            trace = Trace(name)
            roles = ["draft", "challenge", "resolve", "followup"]
            clients = dict.fromkeys(roles, trace)
            result = run_council(
                case["spec"],
                clients,
                lambda code, case=case: public(case, code),
                **options,
                trails=memories[arm],
            )
            assert result["calls"] == len(trace.steps) <= 4
            write_json(
                OUTPUT / "arms" / name / (arm + ".json"), dict(result, requests=[key for key, _ in trace.steps])
            )
        print("compared", name, flush=True)


def grade(case):
    name = case["name"]
    # Post-hoc diagnostic. Reuse the shared first proposal without another model call.
    initial = fixtures.read(OUTPUT / "arms" / name / "solo.json")["requests"][0]
    sample = fixtures.read(OUTPUT / "samples" / name / (initial + ".json"))
    draft = json.loads(sample["calls"][0]["function"]["arguments"])["answer"].strip()
    write_json(
        OUTPUT / "arms" / name / "first.json",
        dict(
            answer=draft,
            calls=1,
            reads=0,
            routes={},
            transfer=0,
            reason="draft",
            decision="A",
            requests=[initial],
        ),
    )
    scores = score(
        case, [fixtures.read(OUTPUT / "arms" / name / (arm + ".json"))["answer"] for arm in [*ARMS, "first"]]
    )
    write_json(OUTPUT / "scores" / (name + ".json"), scores)
    print("graded", name, len(scores), flush=True)


def score(case, answers):
    name = case["name"]
    scores = {}
    for answer in answers:
        digest = sha256(answer.encode()).hexdigest()
        if digest in scores:
            continue
        if case["kind"] in ("ledger", "schedule"):
            diagnostic = public(case, answer)
            scores[digest] = diagnostic["valid"] and (
                json.loads(answer) == case["expected"]
                if case["kind"] == "ledger"
                else diagnostic["delay"] == case["expected"]
            )
        else:
            label = "route-" + digest[:16]
            directory = OUTPUT / label / name
            record = directory / "grade.json"
            if not record.exists():
                state = fixtures.start(label, name, case["case"])
                source = directory / "solution.py"
                code = answer if case["kind"] == "code" else "print(" + repr(answer) + ")"
                source.write_bytes(code.encode())
                docker("cp", str(source), state["container"] + ":/app/solution.py")
                fixtures.grade(label, name, case["case"])
            grade_result = fixtures.read(record)
            if grade_result["tests"].get("status") == "verifier_did_not_complete":
                raise ValueError("Check grader failure " + name)
            scores[digest] = grade_result["resolved"]
    return scores


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("propose", "compare", "grade"), nargs="?", default="propose")
    args = parser.parse_args()
    cases = fixtures.read(OUTPUT / "cases.json")
    with ThreadPoolExecutor(3) as pool:
        if args.phase == "compare":
            panels = [[c for c in cases if c["kind"] == kind] for kind in ("code", "sql", "schedule", "ledger")]
            list(pool.map(compare, panels))
        else:
            for start in range(0, len(cases), 3):
                list(pool.map(grade if args.phase == "grade" else prepare, cases[start : start + 3]))
