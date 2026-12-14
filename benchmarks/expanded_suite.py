"""Larger fixed, harder public subsets with unchanged model budgets."""

import argparse
import json
from pathlib import Path

from . import cross_domain as shared
from .usable_agents import OUTPUT, ROOT, docker, execute, write_json

INPUTS = ROOT / "runs/bench-inputs/expanded-eval"
IMAGE = "antswarm-expanded:20261202"


def cases():
    return json.loads((INPUTS / "cases.json").read_text(encoding="utf-8"))


def prepare():
    from . import expanded_sql, expanded_static

    catalog = expanded_static.prepare(INPUTS, IMAGE)
    catalog.update(expanded_sql.prepare(INPUTS, IMAGE))
    for case in catalog.values():
        case["system"] = shared.SYSTEM
    selection = json.loads((INPUTS / "alfworld/selection.json").read_text())
    commands = ("Command forms: look; inventory; go to RECEPTACLE; open RECEPTACLE; close RECEPTACLE; "
                "take OBJECT from RECEPTACLE; move OBJECT to RECEPTACLE; clean OBJECT with SINKBASIN; "
                "heat OBJECT with MICROWAVE; cool OBJECT with FRIDGE; use LAMP. "
                "Use numbered names from the observations, for example cabinet 1. ")
    for index, task in enumerate(selection["tasks"], 1):
        name = f"expanded-alfworld-{index}"
        catalog[name] = {"benchmark": "alfworld", "task_id": task["member"], "revision": "0.4.2",
            "track": "no_action_menu_large_scenes", "image": IMAGE, "game_file": task["gamefile"],
            "action_menu": False, "system": shared.SYSTEM,
            "instruction": "Complete the household task in this ALFWorld text environment. "
            "Run `python environment.py observe` to read the task and observation. "
            "Take an action with `python environment.py 'COMMAND'`. "
            "The interface returns natural-language observations, done and the step count. "
            "The current admissible action menu is withheld in this track. " + commands +
            "At most 50 environment actions are allowed. Plan from observations, remembering places already searched. "
            "Stop when done is true and submit. Native environment goal completion determines success. "
            "Preserve environment.py and environment.json. No code patch is required."}
    assert len(catalog) == 24
    write_json(INPUTS / "cases.json", catalog)
    write_json(INPUTS / "protocol.json", {
        "selection_before_candidate_runs": True, "tasks": len(catalog),
        "api_model": "deepseek-flash", "thinking": "disabled", "requests_per_task": 36,
        "max_output_tokens": 3072, "ant_workers": 3, "codex_main_plus_children": 3,
        "codex_docker_exec_limit": 36, "alfworld_actions": 50,
        "aider_alfworld": "not_run", "repetitions_per_task": 1,
        "reference_validation_required_before_any_candidate": True,
    })
    print({name: (case["benchmark"], case["task_id"]) for name, case in catalog.items()})


def start(arm, name, *, oracle=False):
    return shared.start(arm, name, oracle=oracle, case=cases()[name])


def grade(arm, name, *, oracle=False, case=None):
    if case is None:
        case = cases()[name]
    directory = OUTPUT / arm / name
    if case["benchmark"] == "alfworld":
        result = shared.grade(arm, name, case=case)
        result["track"] = case["track"]
        write_json(directory / "grade.json", result)
        return result
    state = json.loads((directory / "environment.json").read_text())
    container = state["container"]
    docker("cp", f"{container}:/app/.", str(directory / "candidate-files"), timeout=180)
    if case["benchmark"] == "bird-sql-mini-dev":
        from .expanded_sql import grade as judge
    else:
        from .expanded_static import grade as judge
    result = judge(case, directory, container, oracle=oracle)
    docker("cp", f"{container}:/app/.", str(directory / "final-files"), timeout=180)
    docker("rm", "-f", container)
    print(arm, name, result, flush=True)
    return result


def oracle(name):
    state = start("oracle", name, oracle=True)
    if cases()[name]["benchmark"] == "alfworld":
        probe = execute(state["container"], "python environment.py observe")
        write_json(OUTPUT / "oracle" / name / "bridge-check.json", probe)
        assert probe["exit"] == 0
        assert "admissible_commands" not in json.loads(probe["output"])
        shared.api(state["backend_url"] + "/oracle/" + state["admin_token"], {})
    return grade("oracle", name, oracle=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "start", "grade", "oracle"))
    parser.add_argument("--arm", default="ant-signals")
    parser.add_argument("--case")
    args = parser.parse_args()
    if args.stage == "prepare":
        prepare()
    elif args.stage == "oracle":
        oracle(args.case)
    elif args.stage == "start":
        state = start(args.arm, args.case)
        print(json.dumps({key: value for key, value in state.items() if key != "admin_token"}))
    else:
        grade(args.arm, args.case)


if __name__ == "__main__":
    main()
