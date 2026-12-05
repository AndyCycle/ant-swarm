"""Prepare and score public coding tasks for complete agent implementations."""

import argparse
import io
import json
import os
import subprocess
import tarfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
INPUTS = ROOT / "runs/bench-inputs/usable-agents"
OUTPUT = Path(os.environ.get("ANT_SWARM_EVAL_OUTPUT", ROOT / "runs/usable-agents-20261201"))
TB_REV = "2fd12b88aafdd04a52c298e3940bcb189f9766d6"
TB_TASKS = ("cancel-async-tasks", "kv-store-grpc", "filter-js-from-html")
BC_INDICES = (0, 48, 96)


def fetch(url):
    with urllib.request.urlopen(url, timeout=90) as response:
        return response.read()


def docker(*args, timeout=120, check=True):
    return subprocess.run(["docker", *map(str, args)], capture_output=True, timeout=timeout, check=check)


def execute(container, command, *, timeout=60):
    result = docker("exec", "-w", "/app", container, "timeout", "--kill-after=3", str(timeout),
                    "bash", "-lc", command, timeout=timeout + 20, check=False)
    return {"exit": result.returncode, "output": (result.stdout + result.stderr).decode("utf-8", "replace")}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare():
    INPUTS.mkdir(parents=True, exist_ok=True)
    archive = fetch(f"https://codeload.github.com/laude-institute/terminal-bench-2/zip/{TB_REV}")
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        for member in bundle.infolist():
            parts = Path(member.filename).parts[1:]
            if len(parts) < 2 or parts[0] not in TB_TASKS or member.is_dir():
                continue
            path = INPUTS / "terminal-bench" / Path(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(bundle.read(member))
    rows = json.loads(fetch("https://datasets-server.huggingface.co/rows?dataset=bigcode%2Fbigcodebench-hard"
                            "&config=default&split=v0.1.4&offset=0&length=100"))["rows"]
    tasks = {str(row["row_idx"]): row["row"] for row in rows if row["row_idx"] in BC_INDICES}
    write_json(INPUTS / "bigcodebench-hidden.json", tasks)
    cases = {}
    for name in TB_TASKS:
        path = INPUTS / "terminal-bench" / name
        config = tomllib.loads((path / "task.toml").read_text(encoding="utf-8"))
        cases[name] = {"benchmark": "terminal-bench-2", "task_id": name, "revision": TB_REV,
                       "image": config["environment"]["docker_image"],
                       "instruction": (path / "instruction.md").read_text(encoding="utf-8")}
    for index in BC_INDICES:
        row = tasks[str(index)]
        name = "bigcode-" + row["task_id"].split("/")[1]
        cases[name] = {"benchmark": "bigcodebench-hard", "task_id": row["task_id"], "revision": "v0.1.4",
                       "image": "antswarm-bigcode-selected:20261201",
                       "instruction": row["instruct_prompt"] + "\n\nWrite the complete solution in /app/solution.py.\n"}
    write_json(INPUTS / "cases.json", cases)
    runtime = INPUTS / "runtime"
    runtime.mkdir(exist_ok=True)
    (runtime / "Dockerfile").write_text(
        "FROM alexgshaw/cancel-async-tasks:20251031\n"
        "RUN pip install --no-cache-dir numpy==2.3.0 matplotlib==3.10.7\n"
        "RUN apt-get update && apt-get install -y --no-install-recommends wget "
        "&& rm -rf /var/lib/apt/lists/*\nWORKDIR /app\n", encoding="utf-8")
    print(json.dumps({name: case["task_id"] for name, case in cases.items()}), flush=True)


def cases():
    return json.loads((INPUTS / "cases.json").read_text(encoding="utf-8"))


def start(arm, name):
    case = cases()[name]
    directory = OUTPUT / arm / name
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / "environment.json").exists():
        raise FileExistsError(f"Existing run at {directory}. Select a new ANT_SWARM_EVAL_OUTPUT directory.")
    container = f"antswarm-usable-{uuid4().hex[:12]}"
    docker("run", "-d", "--pull=never", "--name", container, "--label", "org.antswarm.eval=usable-agents",
           "--cpus=2", "--memory=3072m", "--entrypoint", "sleep", case["image"], "infinity", timeout=240)
    docker("exec", container, "mkdir", "-p", "/app")
    state = {"arm": arm, "case": name, "container": container, "image": case["image"],
             "image_id": docker("image", "inspect", "--format", "{{.Id}}", case["image"]).stdout.decode().strip()}
    write_json(directory / "environment.json", state)
    (directory / "instruction.txt").write_text(case["instruction"], encoding="utf-8")
    return state


def grade(arm, name, *, oracle=False):
    case = cases()[name]
    directory = OUTPUT / arm / name
    state = json.loads((directory / "environment.json").read_text(encoding="utf-8"))
    container = state["container"]
    docker("cp", f"{container}:/app/.", str(directory / "candidate-files"), timeout=180)
    docker("exec", container, "mkdir", "-p", "/logs/verifier")
    judge = directory / "verifier"
    judge.mkdir(exist_ok=True)
    if case["benchmark"] == "terminal-bench-2":
        source = INPUTS / "terminal-bench" / name
        if oracle:
            docker("cp", str(source / "solution") + "/.", f"{container}:/solution")
            solved = execute(container, "bash /solution/solve.sh", timeout=850)
            write_json(directory / "oracle.json", solved)
        docker("cp", str(source / "tests") + "/.", f"{container}:/tests")
        config = tomllib.loads((source / "task.toml").read_text(encoding="utf-8"))
        result = execute(container, "bash /tests/test.sh", timeout=int(config["verifier"]["timeout_sec"]))
        write_json(judge / "execution.json", result)
        docker("cp", f"{container}:/logs/verifier/.", judge)
        reward_path = judge / "reward.txt"
        if not reward_path.exists():
            raise RuntimeError(f"Official verifier did not produce a reward for {arm}/{name}")
        reward = int(reward_path.read_text().strip())
        ctrf_path = judge / "ctrf.json"
        ctrf = json.loads(ctrf_path.read_text()) if ctrf_path.exists() else None
        tests = ctrf["results"]["summary"] if ctrf else None
    else:
        data = json.loads((INPUTS / "bigcodebench-hidden.json").read_text())
        row = next(row for row in data.values() if row["task_id"] == case["task_id"])
        if oracle:
            solution = directory / "solution.py"
            solution.write_text(row["complete_prompt"] + row["canonical_solution"], encoding="utf-8")
            docker("cp", solution, f"{container}:/app/solution.py")
        hidden = directory / "hidden-tests.py"
        hidden.write_text(row["test"], encoding="utf-8")
        docker("cp", hidden, f"{container}:/tmp/hidden-tests.py")
        command = "MPLBACKEND=Agg python - <<'PY'\nimport json, unittest\nnamespace={}\nexec(compile(open('/app/solution.py').read(), '/app/solution.py', 'exec'), namespace)\nexec(compile(open('/tmp/hidden-tests.py').read(), '/tmp/hidden-tests.py', 'exec'), namespace)\nsuite=unittest.TestSuite()\nfor key, value in list(namespace.items()):\n    if isinstance(value,type) and issubclass(value,unittest.TestCase) and value is not unittest.TestCase:\n        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(value))\nr=unittest.TextTestRunner(verbosity=2).run(suite)\nreport=dict(tests=r.testsRun, passed=r.testsRun-len(r.failures)-len(r.errors)-len(r.skipped), failed=len(r.failures), errors=len(r.errors), skipped=len(r.skipped), reward=int(r.wasSuccessful() and r.testsRun>0))\nopen('/logs/verifier/result.json','w').write(json.dumps(report))\nPY"
        result = execute(container, command, timeout=240)
        write_json(judge / "execution.json", result)
        docker("cp", f"{container}:/logs/verifier/.", judge)
        if not (judge / "result.json").exists():
            reward, tests = 0, {"status": "candidate_import_error"}
        else:
            tests = json.loads((judge / "result.json").read_text())
            reward = tests["reward"]
    report = {"benchmark": case["benchmark"], "task_id": case["task_id"], "resolved": bool(reward),
              "reward": reward, "tests": tests, "verifier_exit": result["exit"]}
    if name == "filter-js-from-html":
        report["verifier_observations"] = {
            "visible_browser_timeouts": result["output"].count("Test timed out after"),
            "visible_browser_errors": result["output"].count("Error checking for alert:"),
            "upstream_timeout_policy": "treats_browser_timeout_as_pass",
        }
    write_json(directory / "grade.json", report)
    docker("cp", f"{container}:/app/.", str(directory / "final-files"), timeout=180)
    docker("rm", "-f", container)
    print(arm, name, report, flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "start", "grade", "oracle", "regrade"))
    parser.add_argument("--arm", default="ant-signals")
    parser.add_argument("--case")
    args = parser.parse_args()
    if args.stage == "prepare":
        prepare()
    elif args.stage == "start":
        print(json.dumps(start(args.arm, args.case)), flush=True)
    elif args.stage == "oracle":
        start("oracle", args.case)
        grade("oracle", args.case, oracle=True)
    elif args.stage == "regrade":
        directory = OUTPUT / args.arm / args.case
        source = directory / "candidate-files"
        source = source if source.exists() else directory / "final-files"
        if not source.exists():
            raise RuntimeError("Regrading requires a saved candidate")
        if (directory / "environment.json").exists():
            previous = json.loads((directory / "environment.json").read_text(encoding="utf-8"))
            docker("rm", "-f", previous["container"], check=False)
        saved = directory / "before-runtime-fix"
        saved.mkdir(exist_ok=True)
        for name in ("environment.json", "grade.json", "verifier"):
            path = directory / name
            if path.exists():
                if not path.resolve().is_relative_to(OUTPUT.resolve()):
                    raise RuntimeError("Artifact outside experiment directory")
                path.rename(saved / name)
        state = start(args.arm, args.case)
        docker("cp", str(source) + "/.", f"{state['container']}:/app")
        grade(args.arm, args.case)
    else:
        grade(args.arm, args.case)


if __name__ == "__main__":
    main()
