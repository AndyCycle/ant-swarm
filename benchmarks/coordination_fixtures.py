"""Select unseen problems and validate reference solutions before measuring a policy."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import zipfile

from . import colony_suite, cross_domain, dec05_suite, expanded_sql, expanded_suite, further_suite
from .prepare_expanded_alfworld import ARCHIVE_SHA, CATEGORIES
from .usable_agents import OUTPUT, ROOT, docker, execute, write_json

INPUTS = ROOT / "runs/bench-inputs/coordination-20261214"
PANELS = ("bigcode", "bird", "alfworld", "science")
SEED = "ant-swarm-20261214:"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rank(identifier):
    return sha256((SEED + str(identifier)).encode()).hexdigest()


def development():
    return {n: c for n, c in colony_suite.cases().items() if c["benchmark"] != "intercode-ctf"}


def holdout():
    return {n: c for panel in PANELS for n, c in read(INPUTS / (panel + ".json"))["cases"].items()}


def start(arm, name, case, *, oracle=False):
    if case["benchmark"] == "swe-bench-multilingual":
        return dec05_suite.start(arm, name)
    if case["benchmark"] in ("scienceworld", "appworld"):
        return further_suite.start(arm, name, case=case)
    return cross_domain.start(arm, name, oracle=oracle, case=case, isolated=True)


def grade(arm, name, case, *, oracle=False):
    if case["benchmark"] == "swe-bench-multilingual":
        return dec05_suite.grade(arm, name)
    if case["benchmark"] in ("scienceworld", "appworld"):
        return further_suite.grade(arm, name, case=case)
    return expanded_suite.grade(arm, name, case=case, oracle=oracle)


def reference(name, case, attempt=1):
    arm = f"reference-{attempt}"
    directory = OUTPUT / arm / name
    if (directory / "grade.json").exists():
        return read(directory / "grade.json")["resolved"]
    state = start(arm, name, case, oracle=True)
    if case["benchmark"] == "alfworld":
        probe = execute(state["container"], "python environment.py observe")
        assert probe["exit"] == 0 and "admissible_commands" not in json.loads(probe["output"])
        cross_domain.simulator_api(state, "/oracle/" + state["admin_token"], {})
    return grade(arm, name, case, oracle=True)["resolved"]


def science():
    selection = read(further_suite.RESEARCH / "scienceworld-selection.json")
    base = development()
    for old in selection["cases"]:
        template = base[old["case_id"]]
        for variation in old["dev_variations"]:
            if variation == old["variation"]:
                continue
            task = old["task_name"]
            name = f"holdout-science-{task}-{variation}"
            cached = INPUTS / "science-reference" / (name + ".json")
            if not cached.exists():
                result = docker("run", "--rm", "--pull=never", "--network", "none",
                                "--cpus=2", "--memory=4096m", "-e", "JAVA_TOOL_OPTIONS=-Xmx2048m",
                                "-v", (ROOT / "benchmarks/coordination_science.py").as_posix() + ":/reference.py:ro",
                                template["backend_image"], "python", "/reference.py", task, variation, timeout=900)
                proof = next(line for line in result.stdout.decode().splitlines() if line.startswith("VALIDATION="))
                write_json(cached, json.loads(proof.removeprefix("VALIDATION=")))
            proof = read(cached)
            if not proof["passed"]:
                yield name, None
                continue
            instruction = proof["instruction"] + template["instruction"][len(old["instruction"]):]
            visible = INPUTS / "visible" / name
            visible.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "benchmarks/further_runtime/environment.py", visible / "environment.py")
            (visible / "TASK.txt").write_text(instruction, encoding="utf-8")
            yield name, dict(template, task_id=task + "/" + str(variation), variation=variation,
                             instruction=instruction, visible_dir=str(visible))
            break


def bigcode():
    source = expanded_suite.INPUTS / "static"
    rows = [item for n in (0, 100) for item in read(source / f"bigcodebench-rows-{n}.json")["rows"]]
    template = next(c for c in development().values() if c["benchmark"] == "bigcodebench-hard")
    # Prescreened public prompts in hash order. Only offline computation, plotting and local file tasks.
    eligible = {985, 916, 184, 454, 854, 93, 346, 139, 409, 964, 501, 988, 914, 124,
                187, 720, 34, 360, 870, 760, 374, 657, 477, 1077, 637, 678, 560, 654, 955, 990, 503}
    private = INPUTS / "bigcode-private"
    data = {str(i["row_idx"]): i["row"] for i in rows
            if int(i["row"]["task_id"].split("/")[1]) in eligible}
    write_json(private / "bigcodebench-hidden.json", data)
    count = 0
    for index, row in sorted(data.items(), key=lambda pair: rank(pair[1]["task_id"])):
        name = "holdout-bigcode-" + row["task_id"].split("/")[1]
        visible = INPUTS / "visible" / name
        visible.mkdir(parents=True, exist_ok=True)
        (visible / "TASK.txt").write_text(row["instruct_prompt"], encoding="utf-8")
        instruction = row["instruct_prompt"] + "\n\nWrite the complete original function and all necessary imports/constants in /app/solution.py. " \
                      "The evaluator imports this file and runs the original hidden unittest suite. You may run your own checks."
        case = dict(template, task_id=row["task_id"], row_index=int(index), instruction=instruction,
                    visible_dir=str(visible), private_dir=str(private))
        if not all(reference(name, case, i) for i in (1, 2)):
            yield name, None
            continue
        yield name, case
        count += 1
        if count == 12:
            break


def bird():
    base = development()
    root = expanded_suite.INPUTS / "sql"
    source = root / "mini_dev_sqlite.jsonl"
    assert sha256(source.read_bytes()).hexdigest() == expanded_sql.DATA_SHA
    rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
    for db in sorted(expanded_sql.ASSETS):
        template = next(c for c in base.values() if c.get("db_id") == db)
        count = 0
        for row in sorted(rows, key=lambda r: rank(r["question_id"])):
            identifier = row["question_id"]
            if row["db_id"] != db or row["difficulty"] != "challenging" or f"bird-{identifier}" in base:
                continue
            name = f"holdout-bird-{identifier}"
            metadata = expanded_sql._read_query(root / "original" / db / "database.sqlite", row["SQL"])
            if not metadata["row_count"]:
                yield name, None
                continue
            visible = INPUTS / "visible" / name
            shutil.copytree(template["visible_dir"], visible, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("question.json"))
            write_json(visible / "question.json", {k: v for k, v in row.items() if k != "SQL"})
            suffix = template["instruction"].split("\n\nThe original SQLite database", 1)[1]
            instruction = (row["question"] + "\n\nEvidence: " + (row["evidence"] or "(none supplied)")
                           + "\n\nThe original SQLite database" + suffix)
            case = dict(template, task_id=identifier, instruction=instruction, visible_dir=str(visible))
            if not reference(name, case):
                yield name, None
                continue
            yield name, case
            count += 1
            if count == 4:
                break


def alfworld():
    base = development()
    template = base["expanded-alfworld-1"]
    archive = cross_domain.INPUTS / "alfworld/json_2.1.3_tw-pddl.zip"
    assert sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA
    used = {c["task_id"] for c in [*base.values(), *cross_domain.cases().values()] if c["benchmark"] == "alfworld"}
    with zipfile.ZipFile(archive) as bundle:
        for category in CATEGORIES:
            count = 0
            for member in sorted(bundle.namelist(), key=rank):
                if ("/valid_unseen/" + category + "-" not in member or not member.endswith("/game.tw-pddl")
                        or member in used or "Sliced" in member or "movable" in member):
                    continue
                data = bundle.read(member)
                game = json.loads(data)
                if not game["solvable"] or not 1 <= len(game["walkthrough"]) <= 35:
                    continue
                name = "holdout-alfworld-" + rank(member)[:12]
                path = INPUTS / "games" / name / "game.tw-pddl"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                case = dict(template, task_id=member, game_file=str(path), track="unseen_no_action_menu")
                if not reference(name, case):
                    yield name, None
                    continue
                yield name, case
                count += 1
                if count == 2:
                    break


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("panel", choices=PANELS)
    args = parser.parse_args()
    target = INPUTS / (args.panel + ".json")
    if target.exists():
        parser.error(f"Already frozen: {target}")
    cases, excluded = {}, []
    for name, case in {"science": science, "alfworld": alfworld, "bird": bird, "bigcode": bigcode}[args.panel]():
        if case is None:
            excluded.append(name)
        else:
            cases[name] = case
        print(name, "selected" if case is not None else "reference rejected", flush=True)
    assert len(cases) == (6 if args.panel == "science" else 12)
    assert not {(c["benchmark"], c["task_id"]) for c in cases.values()}.intersection(
        (c["benchmark"], c["task_id"]) for c in development().values())
    write_json(target, dict(seed=SEED, cases=cases, excluded=excluded))
