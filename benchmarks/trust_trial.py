"""Matched four-decision repair trial. Only the public signature and documentation go to workers."""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from time import monotonic

from ant_swarm.codex_model import CodexModel
from ant_swarm.feedback import _decision
from .run_signal_feedback import digest, jobs, runner, suite, write_json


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


SOURCE = {"source": "Complete Python solution.py, or an empty string to retain the current version. No fences."}
FIRST = (
    "Revise the draft to satisfy the full public Python contract. Resolve all mismatches including "
    "parameter formats, examples, return values, exceptions and side effects. Preserve working behavior. "
    "Use the given signature and imports. Do not copy doctests into the solution. Submit one action."
)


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
    print(name, "first", code != source, flush=True)
    return spec, code


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    phases = {"first": first}
    parser.add_argument("phase", choices=phases)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    tasks = [(args.out / j[1], j) for j in jobs(args.archive)]
    with ThreadPoolExecutor(3) as pool:
        for i in range(0, len(tasks), 3):
            list(pool.map(phases[args.phase], tasks[i:i + 3]))
