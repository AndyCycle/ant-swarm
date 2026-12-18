"""Two deterministic upstream artifacts, one real consumer. No hidden labels in the prompt."""

import argparse
import json
from pathlib import Path
from threading import Event
from tempfile import TemporaryDirectory

from ant_swarm.codex_model import CodexModel
from ant_swarm.models import Reply
from ant_swarm.orchestration import MODES, execute_flow, validate_flow
from ant_swarm.studio import Board, DEFAULT, validate

CODE = "LR-716"
DATA = (
    "Inventory notes\n" + "This row is informational and contains no serial number.\n" * 60 + "Serial: BU-418"
)


class Publisher:
    def __init__(self):
        self.records = iter([CODE, DATA, None])
        self.step = 0

    def generate(self, *args, **kwargs):
        self.step += 1
        item = next(self.records)
        action = ("terminal", dict(command=f"put {self.step}\n{item}")) if item else ("finish", {})
        return Reply(
            "",
            tool_calls=[
                dict(
                    id=str(self.step),
                    type="function",
                    function=dict(name=action[0], arguments=json.dumps(action[1])),
                )
            ],
        )


def run(base, mode, dense):
    def node(key, items, goal, inputs):
        cfg = dict(
            DEFAULT,
            demo=False,
            workers=[dict(provider="codex", model="gpt-6.1-sol")],
            task=dict(title=key, items=items, goal=goal),
        )
        return dict(id=key, config=cfg, inputs=inputs)

    prompt = (
        "Write the release ID, a slash, then the serial from the inventory. No other text."
        if dense
        else "Write only the release ID. The inventory is irrelevant."
    )
    plan = validate_flow(
        dict(
            title="Exchange test",
            mode=mode,
            budget=12,
            nodes=[
                node("up", ["Release ID", "Inventory"], "Publish the supplied records.", []),
                node("use", ["Result"], prompt, ["up:1", "up:2"]),
            ],
        ),
        validate,
    )
    result = execute_flow(
        plan, base, {"up": {1: Publisher()}, "use": {1: CodexModel()}}, Board, Event(), lambda _: None
    )
    row = result["stages"]["use"]
    expected = CODE + ("/BU-418" if dense else "")
    if row["status"] == "model_error":
        raise RuntimeError("Codex failed")
    return dict(
        mode=mode,
        needs="both" if dense else "short",
        passed=row["data"] == [expected] and row["status"] == "candidate_delivered",
        calls=row["calls"],
        reads=row.get("reads", 0),
        bytes=row["bytes"],
        tokens=row.get("tokens"),
        seconds=row["seconds"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for dense in (False, True):
        for mode in reversed(MODES) if dense else MODES:
            path = args.out / f"{int(dense)}-{mode}.json"
            if not path.exists():
                with TemporaryDirectory() as tmp:
                    record = run(Path(tmp), mode, dense)
                path.write_text(json.dumps(record) + "\n", encoding="utf8")
                print(record, flush=True)
