"""Matched four-decision repair trial. Only the public signature and documentation go to workers."""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
import json
from itertools import product
from pathlib import Path
from time import monotonic

from ant_swarm.codex_model import CodexModel
from ant_swarm.feedback import _decision
from ant_swarm.models import Reply
from ant_swarm import trust
from ant_swarm.trust import FIRST, SOURCE
from .run_signal_feedback import digest, jobs, runner, suite, write_json, execute, docker, OUTPUT


def contract(case):
    rows = suite.read(Path(case["private_dir"]) / "bigcodebench-hidden.json")
    spec = next(r["complete_prompt"] for r in rows.values() if r["task_id"] == case["task_id"])
    func = ast.parse(spec).body[-1]
    assert isinstance(func, ast.FunctionDef) and func.name == "task_func"
    assert len(func.body) == 1 and ast.get_docstring(func)
    return spec


def cached(path, key, action):
    fingerprint = digest(json.dumps(key, ensure_ascii=False))
    if path.exists():
        row = suite.read(path)
        if row["fingerprint"] != fingerprint:
            raise ValueError("Inputs changed for " + path.name)
        return row
    start = monotonic()
    result = action()
    row = dict(result, seconds=monotonic() - start, fingerprint=fingerprint)
    write_json(path, row)
    return row


def ask(path, system, data, tool, fields):
    def request():
        args, usage = _decision(CodexModel(), system, data, tool, fields)
        return {"answer": args, "usage": usage}
    return cached(path, [system, data, tool, fields], request)


def first(job):
    root, (_, name, case, path, source) = job
    draft = suite.read(path / "colony-summary.json")
    assert draft["calls"] + 4 <= 36 and sum(n > 0 for n in draft["calls_by_worker"].values()) == 1
    spec = contract(case)
    response = ask(root / "first.json", FIRST, {"contract": spec, "source": source}, "revise", SOURCE)
    proposed = response["answer"]["source"]
    code = source
    if proposed.strip() and proposed != source:
        check = cached(root / "first-check.json", proposed, lambda: runner(path)(proposed, "pass"))
        if not check["exit"]:
            code = proposed
    return spec, code


def probes(job):
    root, (index, name, _, _, draft) = job
    spec, code = first(job)
    history = trust.check_context(spec, draft, suite.read(root / "first.json")["answer"], code)
    a = ask(root / "a.json", trust.A_PROMPT, history, "test", trust.FIELDS)["answer"]
    for solo in [bool(index % 2), not bool(index % 2)]:
        data = trust.second_context(history, a, solo=solo)
        ask(root / ("self.json" if solo else "b.json"), trust.B_PROMPT, data, "test", trust.TESTS)
    print(name, "probes", flush=True)


POLICIES = {"".join(k for k, on in zip("TXP", flags) if on) or "raw": trust.Policy(*flags)
            for flags in product([False, True], repeat=3)}
POLICIES["solo"] = trust.Policy()


class Trial:
    """Memoize identical model inputs and container runs; record cost once per strategy."""

    def __init__(self, job, solo):
        self.root, (_, _, _, path, _) = job
        self.solo = solo
        self.public = runner(path)
        self.requests = []
        self.executions = {}

    def generate(self, messages, *, tools):
        prompt = messages[0]["content"]
        data = json.loads(messages[1]["content"])
        tool = tools[0]["function"]
        fields = {k: v["description"] for k, v in tool["parameters"]["properties"].items()}
        files = {FIRST: "first", trust.A_PROMPT: "a", trust.B_PROMPT: "self" if self.solo else "b"}
        key = files.get(prompt, "last-" + digest(json.dumps(data)))
        row = ask(self.root / (key + ".json"), prompt, data, tool["name"], fields)
        self.requests.append(key)
        call = {"function": {"name": tool["name"], "arguments": json.dumps(row["answer"])}}
        return Reply("", row["usage"], tool_calls=[call])

    def execute(self, code, script):
        if script == "pass" and code == suite.read(self.root / "first.json")["answer"]["source"]:
            key = "first-check"
            row = cached(self.root / (key + ".json"), code, lambda: self.public(code, script))
        else:
            key = "exec-" + digest(json.dumps([code, script]))
            # run_trust checks each proposal before running any generated tests on it.
            row = cached(self.root / (key + ".json"), [code, script],
                         lambda: self.public(code, script) if script == "pass" else execute(code, script, checks=[]))
        self.executions[key] = row["seconds"]
        return {k: row[k] for k in ("exit", "output")}


def compare(job):
    root, (index, name, _, path, draft) = job
    spec, current = first(job)
    arms = list(POLICIES)
    offset = index % len(arms)
    for arm in arms[offset:] + arms[:offset]:
        trial = Trial(job, arm == "solo")
        out = trust.run_trust(spec, draft, trial, trial.execute, policy=POLICIES[arm],
                              solo=trial.solo, remaining=36 - suite.read(path / "colony-summary.json")["calls"])
        assert out["calls"] == 4
        tests = [suite.read(root / (k + ".json"))["answer"] for k in trial.requests[1:3]]
        write_json(root / "arms" / (arm + ".json"), dict(out, requests=trial.requests,
                   executions=trial.executions, tests=tests))
    print(name, "compared", len(list(root.glob("last-*.json"))), flush=True)


def grade(job):
    root, (_, name, case, _, draft) = job
    first_answer = suite.read(root / "first.json")["answer"]["source"]
    current = draft
    if first_answer.strip() and first_answer != draft and not suite.read(root / "first-check.json")["exit"]:
        current = first_answer
    codes = {"draft": draft, "spec": current}
    for arm in POLICIES:
        codes[arm] = suite.read(root / "arms" / (arm + ".json"))["source"]
    results = {}
    for key, code in codes.items():
        sha = digest(code)
        if sha in results:
            continue
        label = root.parent.name + "-" + key
        record = OUTPUT / label / name / "grade.json"
        if record.exists():
            assert (record.parent / "candidate-files" / "solution.py").read_bytes() == code.encode()
            grade_result = suite.read(record)
        else:
            file = root / "solution.py"
            file.write_bytes(code.encode())
            state = suite.start(label, name, case)
            docker("cp", str(file), state["container"] + ":/app/solution.py")
            grade_result = suite.grade(label, name, case)
        results[sha] = grade_result
    write_json(root / "scores.json", {k: results[digest(v)] for k, v in codes.items()})


def diagnose(job):
    root, (_, name, case, _, _) = job
    assert (root / "scores.json").exists()
    rows = suite.read(Path(case["private_dir"]) / "bigcodebench-hidden.json")
    row = next(r for r in rows.values() if r["task_id"] == case["task_id"])
    code = row["complete_prompt"] + row["canonical_solution"]
    records = {}
    for k in ("a", "b", "self"):
        tests = suite.read(root / (k + ".json"))["answer"]
        records[k] = {}
        for s in trust.SLOTS:
            script = tests[s]
            file = root / ("diag-" + digest(script) + ".json")
            r = cached(file, [code, script], lambda: execute(code, script, checks=[]))
            records[k][s] = {key: r[key] for key in ("exit", "output")}
    write_json(root / "reference.json", records)
    print(name, "diagnosed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    phases = {"first": first, "probes": probes, "compare": compare, "grade": grade, "diagnose": diagnose}
    parser.add_argument("phase", choices=phases)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    tasks = [(args.out / j[1], j) for j in jobs(args.archive)]
    with ThreadPoolExecutor(3) as pool:
        for i in range(0, len(tasks), 3):
            list(pool.map(phases[args.phase], tasks[i:i + 3]))
