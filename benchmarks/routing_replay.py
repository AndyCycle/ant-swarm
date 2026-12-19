"""Exploratory join of frozen outputs. Does not use correctness to select an arm."""

import argparse
import csv
import json
from pathlib import Path


def replay(main, probe):
    def stats(rows):
        return {k: sum(int(r[k]) for r in rows) for k in ("solved", "tokens", "calls")}

    panels = {}
    for arm in ("schema", "profile", "review"):
        selection = [r for r in probe if r["arm"] == arm]
        assert len({r["task"] for r in selection}) == len(selection) == 12
        panels[arm] = dict(total=stats(selection))
        for panel in ("original", "extra"):
            sub = [r for r in selection if r["panel"] == panel]
            assert len(sub) == 6
            panels[arm][panel] = stats(sub)

    substitute = {r["task"]: r for r in probe if r["arm"] == "profile" and r["panel"] == "original"}
    merged = {}
    for arm in sorted({r["arm"] for r in main}):
        rows = [r for r in main if r["arm"] == arm]
        assert {r["task"] for r in rows if r["domain"] == "sql"} == set(substitute)
        merged[arm] = stats([substitute.get(r["task"], r) for r in rows])
    return dict(sql=panels, exploratory_replay=merged)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()

    def read(file):
        with (args.directory / file).open(encoding="utf8", newline="") as f:
            return list(csv.DictReader(f))

    summary = replay(read("cases.csv"), read("sql-probe.csv"))
    args.out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
