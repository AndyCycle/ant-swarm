"""Post-proposal schedule diagnostic. Use public one-job relocations only."""

import argparse
import csv
from time import perf_counter

from .routing_trial import ARMS, OUTPUT, fixtures, public


def improve(case, order):
    """Best improvement with a two-step cap. No optimum or other teams' outputs."""
    checked = public(case, order)
    if not checked["valid"]:
        return order, 0
    cost = checked["delay"]
    count = 0
    for _ in range(2):
        best, next_cost = order, cost
        for i, job in enumerate(order):
            rest = order[:i] + order[i + 1 :]
            for j in range(len(order)):
                if j == i:
                    continue
                trial = rest[:j] + job + rest[j:]
                observation = public(case, trial)
                count += 1
                if observation["valid"] and observation["delay"] < next_cost:
                    best, next_cost = trial, observation["delay"]
        if best == order:
            break
        order, cost = best, next_cost
    return order, count


def audit():
    for case in fixtures.read(OUTPUT / "cases.json"):
        if case["kind"] != "schedule":
            continue
        visible = {k: case[k] for k in ("jobs", "deps", "kind")}
        for arm in [*ARMS, "first"]:
            source = fixtures.read(OUTPUT / "arms" / case["name"] / (arm + ".json"))["answer"]
            start = perf_counter()
            changed, checks = improve(visible, source)
            elapsed = perf_counter() - start
            before, after = public(visible, source), public(visible, changed)
            yield dict(
                task=case["name"],
                arm=arm,
                checks=checks,
                seconds=round(elapsed, 6),
                before=before.get("delay"),
                after=after.get("delay"),
                passed_before=int(before.get("delay") == case["expected"]),
                passed_after=int(after.get("delay") == case["expected"]),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    rows = list(audit())
    with open(args.out, "w", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
