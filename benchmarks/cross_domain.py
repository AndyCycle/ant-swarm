"""Fixed public data-analysis and interactive-planning evaluation fixtures."""

import argparse
import csv
import importlib.util
import json
import secrets
import shutil
import subprocess
import sys
import time
import zipfile
from collections import Counter
from hashlib import sha256
from http.client import RemoteDisconnected
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

from .usable_agents import OUTPUT, ROOT, docker, execute, write_json

INPUTS = ROOT / "runs/bench-inputs/cross-domain"
IMAGE = "antswarm-cross-domain:20261202"
DA_REV = "3d6c4a70198e0a41fadf539f5b43c88b8c1a2d9c"
DA_IDS = (0, 5, 30)
SYSTEM = ("Complete the user's task using the Linux terminal. Inspect available inputs and observations, "
          "take actions, and verify your work. Preserve supplied data and tools. "
          "Keep analysis scripts in /app and temporary checks in /tmp. "
          "Use terminal to proceed and finish when ready. You have at most 36 model requests.")


def cases():
    return json.loads((INPUTS / "cases.json").read_text(encoding="utf-8"))


def api(url, data=None):
    request = Request(url, None if data is None else json.dumps(data).encode(),
                      {"Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def prepare():
    base = f"https://raw.githubusercontent.com/InfiAgent/InfiAgent/{DA_REV}/examples/DA-Agent/"
    for relative in ("data/da-dev-questions.jsonl", "data/da-dev-labels.jsonl", "eval_closed_form.py", "utils/utils.py"):
        path = INPUTS / "dabench" / relative
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(urlopen(base + relative, timeout=90).read())
    selection_path = INPUTS / "alfworld/selection.json"
    if not selection_path.exists():
        archive = INPUTS / "alfworld/json_2.1.3_tw-pddl.zip"
        archive.parent.mkdir(parents=True, exist_ok=True)
        url = "https://github.com/alfworld/alfworld/releases/download/0.4.2/json_2.1.3_tw-pddl.zip"
        if not archive.exists():
            archive.write_bytes(urlopen(url, timeout=180).read())
        checksum = sha256(archive.read_bytes()).hexdigest()
        assert checksum == "5df77ea759f2211a4106082839ddbbb790f1ba4e7d097ed732cf453f72aa36cf"
        selected = []
        with zipfile.ZipFile(archive) as bundle:
            members = sorted(name for name in bundle.namelist() if "/valid_unseen/" in name
                             and name.endswith("/game.tw-pddl") and "Sliced" not in name and "movable" not in name)
            for category in ("pick_clean_then_place_in_recep", "pick_heat_then_place_in_recep", "pick_two_obj_and_place"):
                for member in members:
                    if f"/{category}-" not in member:
                        continue
                    data = bundle.read(member)
                    if json.loads(data)["solvable"]:
                        path = archive.parent / "games" / category / "game.tw-pddl"
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(data)
                        selected.append({"category": category, "member": member, "gamefile": str(path), "sha256": sha256(data).hexdigest()})
                        break
        write_json(selection_path, {"release": "0.4.2", "archive_sha256": checksum, "tasks": selected})
    questions = [json.loads(x) for x in (INPUTS / "dabench/data/da-dev-questions.jsonl").read_text().splitlines()]
    catalog = {}
    for identifier in DA_IDS:
        row = next(x for x in questions if x["id"] == identifier)
        name = f"dabench-{identifier}"
        visible = INPUTS / "visible" / name
        visible.mkdir(parents=True, exist_ok=True)
        table = INPUTS / "dabench/data/da-dev-tables" / row["file_name"]
        table.parent.mkdir(parents=True, exist_ok=True)
        if not table.exists():
            url = f"https://raw.githubusercontent.com/InfiAgent/InfiAgent/{DA_REV}/examples/DA-Agent/data/da-dev-tables/{row['file_name']}"
            table.write_bytes(urlopen(url, timeout=60).read())
        shutil.copyfile(table, visible / row["file_name"])
        with table.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            preview = [next(reader) for _ in range(6)]
        (visible / "schema.txt").write_text(json.dumps({"filename": row["file_name"], "header_and_first_5_rows": preview}, ensure_ascii=False, indent=2), encoding="utf-8")
        instruction = (row["question"] + "\n\nConstraints:\n" + row["constraints"] +
                       "\n\nRequired answer format:\n" + row["format"] +
                       f"\n\nData file: {row['file_name']}, available in /app (or this workspace). "
                       "Analyze the supplied CSV and write solution.py, a complete Python program that reads "
                       "the CSV from the current directory and prints your final answer in the required @name[value] format. "
                       "The evaluator will run python solution.py from that directory. "
                       "You may inspect the CSV and run your program before submitting. Keep supplied data unchanged.")
        catalog[name] = {"benchmark": "infiagent-dabench", "task_id": row["id"], "level": row["level"],
                         "revision": DA_REV, "image": IMAGE, "visible_dir": str(visible),
                         "read_files": ["schema.txt"], "instruction": instruction, "system": SYSTEM}
    selection = json.loads((INPUTS / "alfworld/selection.json").read_text())
    games = selection["tasks"]
    for index, item in enumerate(games):
        name = "alfworld-" + str(index + 1)
        catalog[name] = {"benchmark": "alfworld", "task_id": item["member"], "revision": "0.4.2",
                         "image": IMAGE, "game_file": item["gamefile"], "system": SYSTEM,
                         "instruction": "Complete the household task in this ALFWorld text environment. "
                         "Run `python environment.py observe` to read the task and current observation. "
                         "Take an action with `python environment.py 'COMMAND'`; each response includes "
                         "the new observation, admissible_commands and done. Use the observations to plan. "
                         "At most 50 environment actions are allowed. The task is graded by the native "
                         "environment's goal completion state. When done is true, stop and submit. "
                         "The Python bridge is provided; interact with the environment through it. "
                         "Do not modify the supplied bridge or its configuration. "
                         "There is no source-code patch requirement for this task."}
    write_json(INPUTS / "cases.json", catalog)
    print({name: (x["benchmark"], x["task_id"]) for name, x in catalog.items()})


def start(arm, name, *, oracle=False, case=None, isolated=False):
    if case is None:
        case = cases()[name]
    image = case["image"]
    directory = OUTPUT / arm / name
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / "environment.json").exists():
        raise FileExistsError(f"Existing fixture: {directory}")
    container = "antswarm-cross-" + secrets.token_hex(6)
    state = {"arm": arm, "case": name, "container": container, "image": image,
             "image_id": docker("image", "inspect", "--format", "{{.Id}}", image).stdout.decode().strip()}
    if isolated and case["benchmark"] == "alfworld":
        state["network"] = container + "-net"
        docker("network", "create", "--internal", "--label", "org.antswarm.eval=cross-domain", state["network"])
    docker("run", "-d", "--pull=never", "--name", container, "--label", "org.antswarm.eval=cross-domain",
           *(["--network", state.get("network", "none")] if isolated else []),
           "--cpus=2", "--memory=3072m", "--entrypoint", "sleep", image, "infinity")
    if case["benchmark"] != "alfworld":
        docker("cp", case["visible_dir"] + "/.", f"{container}:/app")
    else:
        backend = container + "-environment"
        token = secrets.token_hex(24)
        docker("run", "-d", "--pull=never", "--name", backend, "--label", "org.antswarm.eval=cross-domain",
               "--cpus=1", "--memory=1024m",
               *(["--network", state["network"]] if isolated else ["-p", "127.0.0.1::8090"]), "-v",
               f"{Path(case['game_file']).as_posix()}:/games/game.tw-pddl:ro", "-e", f"EVAL_ADMIN_TOKEN={token}",
               "-e", f"ORACLE={int(oracle)}", "-e", f"SHOW_ACTION_MENU={int(case.get('action_menu', True))}",
               image, "python", "/opt/alfworld_service.py")
        state.update(backend=backend, admin_token=token)
        if isolated:
            bridge_url = f"http://{backend}:8090"
        else:
            port = docker("port", backend, "8090/tcp").stdout.decode().strip().rsplit(":", 1)[1]
            state["backend_url"] = f"http://127.0.0.1:{port}"
            bridge_url = f"http://host.docker.internal:{port}"
        deadline = time.monotonic() + 90
        while True:
            try:
                initial = simulator_api(state, "/observe")
                break
            except (URLError, RemoteDisconnected, subprocess.CalledProcessError):
                if time.monotonic() > deadline:
                    logs = docker("logs", backend, check=False)
                    raise RuntimeError((logs.stdout + logs.stderr).decode())
                time.sleep(.5)
        bridge = directory / "visible"
        bridge.mkdir()
        shutil.copyfile(ROOT / "benchmarks/cross_domain_runtime/environment.py", bridge / "environment.py")
        write_json(bridge / "environment.json", {"url": bridge_url})
        write_json(directory / "initial-observation.json", initial)
        docker("cp", str(bridge) + "/.", f"{container}:/app")
    write_json(directory / "environment.json", state)
    (directory / "instruction.txt").write_text(case["instruction"], encoding="utf-8")
    return state


def simulator_api(state, path, data=None):
    if "network" in state:
        return backend_api(state, path, data, timeout=30)
    return api(state["backend_url"] + path, data)


def backend_api(state, path, data=None, timeout=180):
    """Read an isolated simulator via Docker, without publishing a host port."""
    body = b"" if data is None else json.dumps(data).encode()
    script = ("import sys,json;from urllib.request import Request,urlopen;n=int(sys.argv[2]);body=sys.stdin.buffer.read(n) if n else b'';"
              "r=Request('http://127.0.0.1:8090'+sys.argv[1],body or None,{'Content-Type':'application/json'});"
              "response=urlopen(r,timeout=int(sys.argv[3]));print(response.read().decode())")
    command = ["docker", "exec", *(["-i"] if body else []), state["backend"], "python", "-c", script,
               path, str(len(body)), str(timeout)]
    result = subprocess.run(command, input=body if body else None, capture_output=True,
                            timeout=timeout + 10, check=True)
    return json.loads(result.stdout)


def grade(arm, name, *, case=None):
    if case is None:
        case = cases()[name]
    directory = OUTPUT / arm / name
    state = json.loads((directory / "environment.json").read_text())
    docker("cp", f"{state['container']}:/app/.", str(directory / "candidate-files"))
    if case["benchmark"] == "infiagent-dabench":
        result = execute(state["container"], "python solution.py", timeout=120)
        write_json(directory / "execution.json", result)
        spec = importlib.util.spec_from_file_location("da_original_evaluator", INPUTS / "dabench/eval_closed_form.py")
        sys.path.insert(0, str(INPUTS / "dabench"))
        evaluator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(evaluator)
        labels = [json.loads(x) for x in (INPUTS / "dabench/data/da-dev-labels.jsonl").read_text().splitlines()]
        label = next(x for x in labels if x["id"] == case["task_id"])
        # A nonempty sentinel retains failed/missing outputs in the original evaluator's denominator.
        response = result["output"] if result["output"] else "<NO_RESPONSE>"
        judged = evaluator.evaluate_responses([label], [{"id": label["id"], "response": response}])[0]
        correctness = judged["correctness"]
        reward = int(result["exit"] == 0 and all(correctness.values()))
        tests = {"tests": len(correctness), "passed": sum(correctness.values()),
                 "failed": len(correctness) - sum(correctness.values())}
        write_json(directory / "original-evaluator.json", judged)
        extras = {"program_exit": result["exit"], "level": case["level"]}
    else:
        result = simulator_api(state, "/admin/" + state["admin_token"])
        reward = int(result["won"])
        tests = {"tests": 1, "passed": reward, "failed": 1 - reward}
        write_json(directory / "environment-trajectory.json", result)
        extras = {"steps": result["steps"], "done": result["done"], "score": result["score"],
                  "max_score": result["max_score"],
                  "commands_outside_admissible_list": sum(not x["in_admissible_list"] for x in result["trace"])}
        docker("rm", "-f", state["backend"])
    report = {"benchmark": case["benchmark"], "task_id": case["task_id"], "reward": reward,
              "resolved": bool(reward), "tests": tests, **extras}
    write_json(directory / "grade.json", report)
    docker("rm", "-f", state["container"])
    if "network" in state:
        docker("network", "rm", state["network"])
    print(arm, name, report, flush=True)
    return report


def oracle(name):
    state = start("oracle", name, oracle=True)
    if cases()[name]["benchmark"] == "alfworld":
        probe = execute(state["container"], "python environment.py observe")
        write_json(OUTPUT / "oracle" / name / "bridge-check.json", probe)
        assert probe["exit"] == 0, probe["output"]
        api(state["backend_url"] + "/oracle/" + state["admin_token"], {})
    else:
        code = {
            "dabench-0": "import pandas as pd\ndf=pd.read_csv('test_ave.csv')\nprint(f'@mean_fare[{df.Fare.mean():.2f}]')\n",
            "dabench-5": "import pandas as pd\ndf=pd.read_csv('test_ave.csv')\nr=(df.SibSp+df.Parch).corr(df.Fare)\nprint(f'@correlation_coefficient[{r:.2f}]')\n",
            "dabench-30": "import pandas as pd\nfrom sklearn.model_selection import train_test_split\nfrom sklearn.linear_model import LinearRegression\nfrom sklearn.metrics import root_mean_squared_error\ndf=pd.read_csv('insurance.csv').dropna(subset=['age','bmi','charges'])\nxtr,xte,ytr,yte=train_test_split(df[['age','bmi']],df.charges,test_size=.2,random_state=42)\np=LinearRegression().fit(xtr,ytr).predict(xte)\nprint(f'@model_rmse[{root_mean_squared_error(yte,p):.2f}]')\n",
        }[name]
        script = OUTPUT / "oracle" / name / "solution.py"
        script.write_text(code, encoding="utf-8")
        docker("cp", str(script), f"{state['container']}:/app/solution.py")
    return grade("oracle", name)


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
        print(json.dumps({k: v for k, v in state.items() if k != "admin_token"}))
    else:
        grade(args.arm, args.case)


if __name__ == "__main__":
    main()
