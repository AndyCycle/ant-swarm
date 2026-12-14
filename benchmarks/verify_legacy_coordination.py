"""Replay archived observations without executing commands or contacting a model."""

import argparse
from collections import deque
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ant_swarm import Reply, run_colony
from ant_swarm.colony import PROTOCOL
from .coordination_fixtures import read
from .usable_agents import ROOT, write_json


def replay(directory, *, stop_at_end=False):
    events = [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    replies = deque(e for e in events if e["event"] == "model_replied")
    outputs = deque(e for e in events if e["event"] == "evidence" and e["kind"] in ("observation", "public_check"))
    count, differences = len(replies), []
    old = read(directory / "episode.json")

    class RecordedModel:
        def generate(self, messages, *, tools, tool_choice):
            event = replies.popleft()
            saved = read(directory / f"request-{event['request']:02d}.json")
            if (saved["messages"], saved["tools"], saved["tool_choice"]) != (messages, tools, tool_choice):
                differences.append(event["request"])
            return Reply(event["text"], event["usage"], tool_calls=event["tool_calls"])

    def execute(command):
        event = outputs.popleft()
        data = event["payload"]
        assert event["kind"] == "observation" or data["name"].startswith("worker-test:")
        assert command == data["command"]
        return {"exit": data["exit"], "output": data["output"]}

    def check():
        event = outputs.popleft()
        assert event["kind"] == "public_check" and not event["payload"]["name"].startswith("worker-test:")
        record = event["payload"]
        if (stop_at_end and record["name"] == "public-task-state"
                and json.loads(record["output"])["observation"]["done"]):
            record = dict(record, closed=True)
        return [record]

    system, instruction = read(directory / "request-01.json")["messages"][:2]
    with TemporaryDirectory() as output:
        report = run_colony(instruction["content"], RecordedModel(), execute, check, output,
                            system=system["content"].removesuffix("\n\n" + PROTOCOL), coordination="legacy",
                            workers=old["workers"])
    if stop_at_end:
        assert count - len(replies) == report["calls"]
        return dict(calls=report["calls"], status=report["status"], different_request_indices=differences)
    assert not replies and not outputs
    keys = ("status", "calls", "handoffs", "terminal_calls", "public_check_runs", "evidence_count", "final_public_checks")
    return dict(requests=count, different_request_indices=differences,
                summary_match=all(report[k] == old[k] for k in keys))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local 2026-12-05 ant-colony directory")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    names = read(ROOT / "docs/evaluation/coordination/protocol.json")["panels"]["development"]
    records = {n: replay(args.source / n) for n in names}
    report = dict(cases=len(records), requests=sum(r["requests"] for r in records.values()),
                  different_requests=sum(len(r["different_request_indices"]) for r in records.values()),
                  matching_summaries=sum(r["summary_match"] for r in records.values()))
    write_json(args.out, dict(totals=report, records=records))
    print(report)
    if report["different_requests"] or report["matching_summaries"] != report["cases"]:
        raise SystemExit(1)
