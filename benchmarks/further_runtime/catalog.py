"""Trusted preparation: export public task fields separately from original references."""

import json
from pathlib import Path

from appworld import update_root
from appworld.task import Task

update_root("/reference")
selected = json.loads(Path("/selection/selected-tasks.json").read_text())["tasks"]
rows = []
for identifier in selected:
    task = Task.load(task_id=identifier, ground_truth_mode="full")
    rows.append({"task_id": identifier, "instruction": task.instruction, "supervisor": dict(task.supervisor),
                 "datetime": task.datetime.isoformat(), "apps": dict(task.app_descriptions)})
    path = Path("/prepared/references") / (identifier + ".py")
    path.parent.mkdir(exist_ok=True)
    path.write_text(task.ground_truth.compiled_solution_code + "\nsolution(apis, requester)\n", encoding="utf-8")
Path("/prepared/public_catalog.json").write_text(json.dumps(rows, indent=2, default=str), encoding="utf-8")
print("Exported", len(rows), "public descriptors and private references")
