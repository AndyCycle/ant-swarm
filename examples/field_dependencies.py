"""Run a field migration with and without a scheduler-only dependency."""

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path

from ant_swarm import Reply, Signal, Task, run


def field_task(watch):
    # The API matches the old schema, so its own check initially passes.
    inputs = {"schema": "spec", "api": "schema", "leaderboard": "api", "docs": "api"}
    items = {name: {"field": field} for name, field in
             (("spec", "points"), ("schema", "score"), ("api", "score"), ("leaderboard", "total"), ("docs", "total"))}

    def check(state):
        repairs = []
        for target, source in inputs.items():
            if state[target] != state[source]:
                upstream = ("schema",) if watch and source == "api" else ()
                repairs.append(Signal(target, "Copy the field from the input.", reads=(source,), watches=upstream))
        return repairs

    return Task(items, tuple(inputs), check)


class CopyField:
    def generate(self, messages):
        request = json.loads(messages[-1]["content"])
        source, = [value for name, value in request["artifacts"].items() if name != request["target"]]
        return Reply(json.dumps({"content": source}), model="local-copy")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    output = args.out or Path("runs") / ("field-dependencies-" + stamp)
    for label in ("direct", "watch"):
        result = run(field_task(label == "watch"), CopyField(), output / label,
                     strategy="ready", workers=3, max_calls=36)
        print(label, {k: result[k] for k in ("status", "calls", "rounds", "stale", "rewrites", "input_bytes")})
        if result["status"] != "passed":
            raise SystemExit(1)
    print("Run files:", output.resolve())
