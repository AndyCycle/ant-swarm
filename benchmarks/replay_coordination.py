"""Measure communication on frozen action traces. Never execute the recorded commands."""

import argparse
import json
from collections import Counter
from pathlib import Path

from ant_swarm.traces import present, view


def audit(directory):
    records = []
    seen_checks = set()
    counters = Counter()
    closed = False
    for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["event"] == "evidence":
            if event["kind"] == "public_check":
                data = event["payload"]
                key = event["revision"], data["name"]
                counters["check_records"] += 1
                counters["same_revision_check_records"] += key in seen_checks
                seen_checks.add(key)
                if data["name"] == "public-task-state":
                    closed |= json.loads(data["output"])["observation"].get("done") is True
            if event["kind"] in ("observation", "public_check"):
                records.append(event)
        if event["event"] == "claimed":
            job = {k: event[k] for k in ("signal", "evidence", "revision")}
            snapshot = view(records, job, event["worker"], 36 - counters["requests"])
            projected = [{}, {}]
            present(projected, snapshot)
            size = len(projected[-1]["content"].encode())
            if job["evidence"] is not None:
                counters["claims_with_reference"] += 1
                ids = {r["id"] for r in snapshot["shared_world"]["evidence"]}
                counters["claims_retaining_reference"] += job["evidence"] in ids
        if event["event"] != "model_replied":
            continue
        counters["requests"] += 1
        counters["requests_after_public_done"] += closed
        counters["publish_calls"] += sum(t["function"]["name"] == "publish_evidence"
                                         for t in event["tool_calls"] or [])
        path = directory / f"request-{event['request']:02d}.json"
        request = json.loads(path.read_text(encoding="utf-8"))
        frames = [m["content"].encode() for m in request["messages"]
                  if m["role"] == "user" and m["content"].startswith('{"claimed_work":')]
        assert frames and json.loads(frames[-1])["claimed_work"] == job
        counters["board_bytes"] += sum(map(len, frames))
        counters["older_frame_bytes"] += sum(map(len, frames[:-1]))
        counters["projected_board_bytes"] += size
    return counters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Original arm with per-case events and requests")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    cases = {p.parent.name: audit(p.parent) for p in sorted(args.source.glob("*/events.jsonl"))}
    if not cases:
        parser.error("No case traces found")
    total = Counter()
    for counts in cases.values():
        total.update(counts)
    report = dict(unit="UTF-8 bytes of board message content across model requests",
                  design="Historical actions and worker assignments held fixed. No model or grader rerun.",
                  totals=total, cases=cases)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(len(cases), dict(total))


if __name__ == "__main__":
    main()
