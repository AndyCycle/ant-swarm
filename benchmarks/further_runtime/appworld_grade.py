"""Trusted original AppWorld evaluator, given original data and submitted end DBs."""

import json
import os
import shutil
from pathlib import Path

from appworld import update_root
from appworld.evaluator import evaluate_task

root = Path("/appworld-root")
root.mkdir(exist_ok=True)
(root / "data").symlink_to("/reference/data", target_is_directory=True)
task = os.environ["TASK_ID"]
destination = root / "experiments/outputs/candidate/tasks" / task / "dbs"
shutil.copytree("/submitted", destination)
update_root(str(root))
tracker = evaluate_task(task_id=task, experiment_name="candidate", suppress_errors=True, save_report=True)
result = {"success": tracker.success, "passed": tracker.pass_count, "failed": tracker.fail_count,
          "tests": tracker.num_tests, "original": tracker.to_dict()}
Path("/result/score.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
