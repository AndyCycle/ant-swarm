"""Frozen old24, legacyALF3 and two additional original-scored stateful domains."""

import argparse
import json
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from . import cross_domain, expanded_suite
from .usable_agents import OUTPUT, ROOT, docker, execute, write_json

INPUTS = ROOT / "runs/bench-inputs/further-eval"
RESEARCH = ROOT / "runs/bench-inputs/further-eval-research"
IMAGE = "antswarm-expanded:20261202"
APP_IMAGE = "antswarm-appworld:20261202"
SCI_IMAGE = "antswarm-scienceworld:20261202"
PUBLIC_VOLUME = "antswarm-appworld-public-probe-20261202"
PRIVATE_VOLUME = "antswarm-appworld-reference-20261202"


def backend_api(state, path, data=None, timeout=180):
    body = b"" if data is None else json.dumps(data).encode()
    script = ("import sys,json;from urllib.request import Request,urlopen;n=int(sys.argv[2]);body=sys.stdin.buffer.read(n) if n else b'';"
              "r=Request('http://127.0.0.1:8090'+sys.argv[1],body or None,{'Content-Type':'application/json'});"
              "response=urlopen(r,timeout=int(sys.argv[3]));print(response.read().decode())")
    command = ["docker", "exec", *(["-i"] if body else []), state["backend"], "python", "-c", script,
               path, str(len(body)), str(timeout)]
    result = subprocess.run(command, input=body if body else None, capture_output=True,
                            timeout=timeout + 10, check=True)
    return json.loads(result.stdout)


def cases():
    return json.loads((INPUTS / "cases.json").read_text(encoding="utf-8"))


def prepare():
    catalog = expanded_suite.cases()
    old = cross_domain.cases()
    for index in range(1, 4):
        catalog[f"legacy-alfworld-{index}"] = old[f"alfworld-{index}"]
    science = json.loads((RESEARCH / "scienceworld-selection.json").read_text())
    for row in science["cases"]:
        name = row["case_id"]
        catalog[name] = {"benchmark": "scienceworld", "task_id": row["task_name"] + "/" + str(row["variation"]),
            "revision": science["source_commit"], "image": IMAGE, "backend_image": SCI_IMAGE,
            "task_name": row["task_name"], "variation": row["variation"], "terminal_timeout": 120,
            "read_files": ["TASK.txt"], "system": cross_domain.SYSTEM,
            "instruction": row["instruction"] + "\n\nThis is the original ScienceWorld text simulator. "
            "Use `python environment.py observe` for public observation and `python environment.py 'COMMAND'` for "
            "a native text action. Use the original command language, for example look around, inventory, open, "
            "go to, pick up, move, use, connect, activate, focus on, mix, and wait. "
            "No current valid-action list is supplied. The server uses complete original reset/step transitions. "
            "The limit is 200 submitted actions, and the original move limit is 200. "
            "Original goal score and native completion determine the final result. Preserve environment.py and "
            "environment.json. You may write scripts to act and inspect responses; no final source patch is required."}
    for row in json.loads((INPUTS / "appworld/public_catalog.json").read_text()):
        name = "appworld-" + row["task_id"]
        catalog[name] = {"benchmark": "appworld", "task_id": row["task_id"], "revision": "0.1.3.post1/data-0.1.0",
            "image": IMAGE, "backend_image": APP_IMAGE, "terminal_timeout": 120, "read_files": ["TASK.txt"],
            "system": cross_domain.SYSTEM,
            "instruction": row["instruction"] + "\n\nSupervisor: " + json.dumps(row["supervisor"]) +
            "\nSimulated datetime: " + row["datetime"] + "\nAvailable apps: " + json.dumps(row["apps"]) +
            "\n\nThis is AppWorld. `python environment.py observe` returns public task/submission status. "
            "`python environment.py 'PYTHON_CODE'` executes that code in a persistent official AppWorld namespace "
            "with `apis` and `requester`. Print API results for feedback. Discover apps/APIs using "
            "apis.api_docs.show_app_descriptions(), apis.api_docs.show_api_descriptions(app_name='...'), "
            "apis.api_docs.show_api_doc(app_name='...', api_name='...'), or "
            "apis.api_docs.search_api_docs(query='...', page_index=0, page_limit=5). "
            "Call functional APIs as apis.APP.API(**parameters). Submit with "
            "apis.supervisor.complete_task(answer=None, status='success') (provide an answer if requested). "
            "The public done flag records submission or the200-cell limit; the original hidden state assertions "
            "determine actual success afterwards. The execution backend contains no task ground_truth directories "
            "and has no internet access. Use only the provided public API environment, not benchmark answers or "
            "private internals. Preserve the supplied bridge/configuration. You may write local scripts to call "
            "the bridge; no final source patch is required."}
    assert len(catalog) == 39
    write_json(INPUTS / "cases.json", catalog)
    for name, case in catalog.items():
        if case["benchmark"] in ("scienceworld", "appworld"):
            visible = INPUTS / "visible" / name
            visible.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "benchmarks/further_runtime/environment.py", visible / "environment.py")
            (visible / "TASK.txt").write_text(case["instruction"], encoding="utf-8")
    print("Prepared", len(catalog), "cases, including12 new tasks")


def start(arm, name):
    case = cases()[name]
    if case["benchmark"] not in ("scienceworld", "appworld"):
        return cross_domain.start(arm, name, case=case)
    directory = OUTPUT / arm / name
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / "environment.json").exists():
        raise FileExistsError(directory)
    suffix = secrets.token_hex(6)
    container, backend, network = "antswarm-further-" + suffix, "antswarm-further-" + suffix + "-world", "antswarm-further-" + suffix
    token = secrets.token_hex(24)
    config = {"kind": case["benchmark"], "task_id": case["task_id"]}
    if case["benchmark"] == "scienceworld":
        config.update(task_name=case["task_name"], variation=case["variation"])
    state = {"arm": arm, "case": name, "container": container, "backend": backend, "network": network,
             "image": IMAGE, "backend_image": case["backend_image"], "admin_token": token,
             "backend_url": f"http://{backend}:8090", "admin_transport": "owned-docker-exec-localhost"}
    for key, tag in (("image_id", IMAGE), ("backend_image_id", case["backend_image"])):
        state[key] = docker("image", "inspect", "--format", "{{.Id}}", tag).stdout.decode().strip()
    write_json(directory / "environment.json", state)
    docker("network", "create", "--internal", "--label", "org.antswarm.eval=further", network)
    mounts = ["-v", PUBLIC_VOLUME + ":/public-source:ro"] if case["benchmark"] == "appworld" else []
    docker("run", "-d", "--pull=never", "--name", backend, "--network", network, "--label", "org.antswarm.eval=further",
           "--cpus=2", "--memory=4096m", *mounts,
           "-e", "JAVA_TOOL_OPTIONS=-Xmx2048m", "-e", "EVAL_ADMIN_TOKEN=" + token,
           "-e", "FURTHER_TASK_CONFIG=" + json.dumps(config), case["backend_image"], "python", "/opt/further_backend.py")
    deadline = time.monotonic() + 180
    while True:
        try:
            initial = backend_api(state, "/observe", timeout=10)
            break
        except subprocess.CalledProcessError:
            running = docker("inspect", "--format", "{{.State.Running}}", backend).stdout.decode().strip()
            if running != "true":
                raise RuntimeError(docker("logs", backend).stderr.decode())
            if time.monotonic() > deadline:
                raise RuntimeError(docker("logs", backend).stdout.decode())
            time.sleep(.5)
    docker("run", "-d", "--pull=never", "--name", container, "--network", network, "--label", "org.antswarm.eval=further",
           "--cpus=2", "--memory=3072m", "--entrypoint", "sleep", IMAGE, "infinity")
    visible = directory / "visible"
    shutil.copytree(INPUTS / "visible" / name, visible)
    write_json(visible / "environment.json", {"url": f"http://{backend}:8090"})
    write_json(directory / "initial-observation.json", initial)
    docker("cp", str(visible) + "/.", container + ":/app")
    (directory / "instruction.txt").write_text(case["instruction"], encoding="utf-8")
    return state


def grade(arm, name):
    case = cases()[name]
    if name in expanded_suite.cases():
        return expanded_suite.grade(arm, name)
    if case["benchmark"] == "alfworld":
        return cross_domain.grade(arm, name, case=case)
    directory = OUTPUT / arm / name
    state = json.loads((directory / "environment.json").read_text())
    docker("cp", state["container"] + ":/app/.", str(directory / "candidate-files"))
    snapshot = backend_api(state, "/admin/" + state["admin_token"])
    write_json(directory / "environment-trajectory.json", snapshot)
    if case["benchmark"] == "scienceworld":
        reward = int(snapshot["won"])
        tests = {"tests": 1, "passed": reward, "failed": 1 - reward}
        extra = {"score": snapshot["score"], "raw_score": snapshot["raw_score"],
                 "native_completed": snapshot["native_completed"], "moves": snapshot["moves"]}
    else:
        submitted, verifier = directory / "submitted-dbs", directory / "appworld-verifier"
        submitted.mkdir()
        verifier.mkdir()
        docker("cp", state["backend"] + ":" + snapshot["output_dbs"] + "/.", str(submitted))
        result = docker("run", "--rm", "--network", "none", "--cpus=2", "--memory=4096m",
                        "-v", PRIVATE_VOLUME + ":/reference:ro", "-v", submitted.as_posix() + ":/submitted:ro",
                        "-v", verifier.as_posix() + ":/result", "-e", "TASK_ID=" + case["task_id"],
                        APP_IMAGE, "python", "/opt/appworld_grade.py", timeout=180)
        write_json(verifier / "execution.json", {"exit": result.returncode, "stdout": result.stdout.decode(),
                                                  "stderr": result.stderr.decode()})
        scored = json.loads((verifier / "score.json").read_text())
        reward = int(scored["success"])
        tests = {key: scored[key] for key in ("tests", "passed", "failed")}
        extra = {"metric": "original-task-goal-completion", "submitted": snapshot["public"]["done"]}
    result = {"benchmark": case["benchmark"], "task_id": case["task_id"], "revision": case["revision"],
              "reward": reward, "resolved": bool(reward), "tests": tests, "steps": snapshot["steps"], **extra}
    write_json(directory / "grade.json", result)
    docker("rm", "-f", state["container"], state["backend"])
    docker("network", "rm", state["network"])
    print(arm, name, result, flush=True)
    return result


def oracle(name):
    case = cases()[name]
    state = start("oracle", name)
    probe = execute(state["container"], "python environment.py observe", timeout=120)
    assert probe["exit"] == 0, probe
    write_json(OUTPUT / "oracle" / name / "bridge-probe.json", probe)
    if case["benchmark"] == "scienceworld":
        path = RESEARCH / "scienceworld-oracle" / name / "original-gold-actions.json"
        actions = json.loads(path.read_text())
        for action in actions:
            result = backend_api(state, "/step", {"command": action})
            if result["done"]:
                break
    else:
        code = (INPUTS / "appworld/references" / (case["task_id"] + ".py")).read_text(encoding="utf-8")
        backend_api(state, "/step", {"command": code})
    return grade("oracle", name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "start", "grade", "oracle"))
    parser.add_argument("--arm", default="ant-signals")
    parser.add_argument("--case")
    args = parser.parse_args()
    if args.stage == "prepare":
        prepare()
    elif args.stage == "start":
        state = start(args.arm, args.case)
        print(json.dumps({key: value for key, value in state.items() if key != "admin_token"}))
    elif args.stage == "grade":
        grade(args.arm, args.case)
    else:
        oracle(args.case)
