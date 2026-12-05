"""Run small external benchmark samples through the ant-swarm runner."""

import argparse
import ast
import difflib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from ant_swarm import CompatibleModel, Signal, Task, run

BFCL_CATEGORIES = ("parallel", "parallel_multiple")
BFCL_INDICES = (0, 30, 60, 90, 120, 150)
SWE_FILE = "astropy/modeling/separable.py"
SWE_INSTANCE = "astropy__astropy-12907"
COOPER_REPO = "samuelcolvin_dirty_equals_task"
COOPER_FILES = ("dirty_equals/__init__.py", "dirty_equals/_other.py")
VARIANTS = (("fixed", "fixed", 3), ("signals", "signals", 3), ("solo", "signals", 1))
BFCL_PROFILE = "DeepSeek-V3.2-Exp"


def _write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _jsonl(path):
    return {row["id"]: row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines())}


def _snapshot(directory):
    url = (directory / "world.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(url, uri=True)) as db:
        return {name: json.loads(content) for name, content in db.execute("SELECT name, content FROM artifacts")}


def _bfcl_cases(inputs):
    cases = {}
    for category in BFCL_CATEGORIES:
        rows = _jsonl(inputs / f"BFCL_v4_{category}.json")
        cases.update((f"{category}_{index}", rows[f"{category}_{index}"]) for index in BFCL_INDICES)
    return cases


def _bfcl_task(cases):
    question_ids = {key: f"prompt/{key}" for key in cases}
    artifacts = {key: {"calls": None} for key in cases}
    artifacts.update({question_ids[key]: {"messages": case["question"][0], "tools": case["function"]}
                      for key, case in cases.items()})

    def check(world):
        pending = []
        for key, prompt in question_ids.items():
            names = {tool["name"] for tool in world[prompt]["tools"]}
            calls = world[key].get("calls")
            if not isinstance(calls, list) or not calls or not all(
                isinstance(call, dict) and set(call) == {"name", "arguments"}
                and isinstance(call["name"], str) and call["name"] in names
                and isinstance(call["arguments"], dict) for call in calls
            ):
                pending.append(Signal(key, (
                    'Answer the user with all requested independent tool calls. The replacement object '
                    'must have a "calls" list of {"name": "tool.name", "arguments": {...}}. '
                    'Copy function and parameter names exactly from the provided tool definitions.'
                ), (prompt,)))
        return pending

    return Task(artifacts, tuple(cases), check)


def _apply_edits(files, proposal):
    edits = proposal.get("edits")
    if not isinstance(edits, list) or not edits:
        raise ValueError("Provide at least one edit.")
    updated = dict(files)
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"file", "old", "new"} or not all(
            isinstance(value, str) for value in edit.values()
        ):
            raise ValueError("Every edit needs string fields file, old, and new.")
        name, old, new = edit["file"], edit["old"], edit["new"]
        if name not in updated or not old or updated[name].count(old) != 1 or old == new:
            raise ValueError("An edit must target a supplied file and replace a unique exact old string with different text.")
        updated[name] = updated[name].replace(old, new, 1)
    for name, text in updated.items():
        try:
            ast.parse(text, filename=name)
        except SyntaxError as exc:
            raise ValueError(f"Edits yield invalid Python in {name} at line {exc.lineno}.") from None
    return updated


def _code_task(files, problems):
    artifacts = {"source": {"files": files}}
    for target, problem in problems.items():
        artifacts[target] = {"edits": None}
        artifacts[f"request/{target}"] = {"request": problem}

    def check(world):
        latest = world["source"]["files"]
        pending = []
        prior = []
        for target in problems:
            try:
                latest = _apply_edits(latest, world[target])
            except ValueError as exc:
                pending.append(Signal(target, (
                    'Implement the supplied request in the Python source. Return a replacement object '
                    'with an "edits" list of {"file": "path", "old": "exact text", "new": "replacement text"}. '
                    'Apply the prior feature edits shown in the snapshot in feature order before choosing old text. '
                    'A prior feature with null edits has no changes yet. Preserve other behavior. '
                    f'Current validation: {exc}'
                ), ("source", f"request/{target}", *prior)))
            prior.append(target)
        return pending

    return Task(artifacts, tuple(problems), check)


def _make_patch(files, targets, directory):
    snapshot = _snapshot(directory)
    updated = files
    for target in targets:
        updated = _apply_edits(updated, snapshot[target])
    return "".join(
        line for name in files for line in difflib.unified_diff(
            files[name].splitlines(keepends=True), updated[name].splitlines(keepends=True),
            fromfile=f"a/{name}", tofile=f"b/{name}",
        )
    )


def _generate(args):
    model = CompatibleModel(args.base_url, args.model, api_key=os.environ[args.key_env],
                            max_tokens=384 if args.suite == "bfcl" else 1800,
                            no_thinking=args.no_thinking)
    if args.suite == "bfcl":
        task = _bfcl_task(_bfcl_cases(args.inputs))
        variants = VARIANTS
        budget = len(task.editable) + 2
    elif args.suite == "swe":
        metadata = json.loads((args.inputs / "swe-verified-issue.json").read_text(encoding="utf-8"))
        files = {SWE_FILE: (args.inputs / "astropy-separable.py").read_text(encoding="utf-8")}
        task = _code_task(files, {SWE_INSTANCE: metadata["problem_statement"]})
        variants = (("signals", "signals", 1),)
        budget = 3
    else:
        files = {name: (args.inputs / "cooper-source" / name).read_text(encoding="utf-8") for name in COOPER_FILES}
        task = _code_task(files, {f"feature{i}": (args.inputs / f"cooper-feature{i}.md").read_text(encoding="utf-8")
                                  for i in (2, 3)})
        variants = tuple((label, strategy, min(workers, 2)) for label, strategy, workers in VARIANTS)
        budget = 6

    args.out.mkdir(parents=True)
    for label, strategy, workers in variants:
        directory = args.out / label
        report = run(task, model, directory, strategy=strategy, workers=workers, max_calls=budget)
        print(label, report["status"], "calls", report["calls"], "stale", report["stale"], flush=True)
        if args.suite != "bfcl" and report["status"] == "passed":
            patch = _make_patch(files, task.editable, directory)
            (directory / "candidate.patch").write_bytes(patch.encode("utf-8"))
            if args.suite == "swe":
                _write_json(directory / "predictions.json", [{
                    "instance_id": SWE_INSTANCE, "model_name_or_path": "ant-swarm", "model_patch": patch,
                }])


def _grade_bfcl(args):
    import sys
    from types import ModuleType, SimpleNamespace
    from unittest.mock import patch

    from bfcl_eval.constants.enums import Language

    # BFCL's model registry eagerly imports inference SDKs. The pinned prompt
    # profile only controls function-name normalization in the AST checker.
    config = ModuleType("bfcl_eval.constants.model_config")
    config.MODEL_CONFIG_MAPPING = {BFCL_PROFILE: SimpleNamespace(underscore_to_dot=False)}
    with patch.dict(sys.modules, {config.__name__: config}):
        from bfcl_eval.eval_checker.ast_eval.ast_checker import ast_checker

    cases = _bfcl_cases(args.inputs)
    answers = {}
    for category in BFCL_CATEGORIES:
        answers.update(_jsonl(args.inputs / f"answer-BFCL_v4_{category}.json"))
    for label, _, _ in VARIANTS:
        directory = args.out / label
        snapshot = _snapshot(directory)
        pending = json.loads((directory / "summary.json").read_text(encoding="utf-8"))["pending"]
        grades = {}
        for key, case in cases.items():
            if key in pending:
                grades[key] = {"valid": False, "error_type": "missing_or_invalid_output"}
                continue
            output = [{call["name"]: call["arguments"]} for call in snapshot[key]["calls"]]
            category = key.rsplit("_", 1)[0]
            grades[key] = ast_checker(case["function"], output, answers[key]["ground_truth"],
                                      Language.PYTHON, category, BFCL_PROFILE)
        passed = sum(grade["valid"] for grade in grades.values())
        _write_json(directory / "official-grades.json", {"passed": passed, "total": len(cases), "cases": grades})
        print(label, f"{passed}/{len(cases)}", flush=True)


def _grade_cooper(args):
    from cooperbench.eval.sandbox import test_solo

    for label, _, _ in VARIANTS:
        directory = args.out / label
        patch = directory / "candidate.patch"
        if not patch.is_file():
            print(label, "missing candidate patch", flush=True)
            continue
        grade = test_solo(COOPER_REPO, 43, 2, 3, patch=patch.resolve(), backend="docker",
                          dataset_dir=(args.inputs / "cooper-grade").resolve())
        _write_json(directory / "official-grades.json", grade)
        print(label, "IsMac", grade["feature1"]["passed"], "IsEmail", grade["feature2"]["passed"],
              "both", grade["both_passed"], "error", grade["error"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("generate", "grade"))
    parser.add_argument("suite", choices=("bfcl", "swe", "cooper"))
    parser.add_argument("--inputs", type=Path, default=Path("runs/bench-inputs"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base-url", default="https://api.deepseek.com")
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--key-env", default="ANT_SWARM_DEEPSEEK_KEY")
    parser.add_argument("--no-thinking", action="store_true")
    args = parser.parse_args()
    if args.stage == "generate":
        if not os.environ.get(args.key_env):
            parser.error(f"set the API key environment variable {args.key_env}")
        _generate(args)
    elif args.suite == "bfcl":
        _grade_bfcl(args)
    elif args.suite == "cooper":
        _grade_cooper(args)
    else:
        parser.error("use benchmarks/swe_grade.py with the upstream SWE-bench harness arguments")


if __name__ == "__main__":
    main()
