"""Audit budgets, ablations, evidence handoffs, frozen sources and fresh scores."""

import hashlib
import csv
import json
import sqlite3
from collections import Counter
from pathlib import Path

from . import colony_suite
from .run_colony_eval import ARMS
from .summarize_further import requests, usage
from .usable_agents import OUTPUT, ROOT, write_json


def validate():
    protocol = json.loads((OUTPUT / "protocol.json").read_text())
    assert all(hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
               for path, digest in protocol["source_sha256"].items())
    records = []
    timings = []
    colony_episodes = []
    matched = []
    with (ROOT / "runs/codex-deepseek-eval-20261205/all48-case-metrics.csv").open(encoding="utf-8-sig") as stream:
        historical = {r["case"]: Path(r["source_directory"]) for r in csv.DictReader(stream) if r["arm"] == "ant-signals"}
    for name in sorted(colony_suite.cases()):
        images = []
        for arm in ARMS:
            directory = OUTPUT / arm / name
            grade = json.loads((directory / "grade.json").read_text())
            episode = json.loads((directory / "episode.json").read_text())
            environment = json.loads((directory / "environment.json").read_text())
            images.append((environment["image_id"], environment.get("backend_image_id")))
            assert grade["task_id"] == colony_suite.cases()[name]["task_id"]
            logs = requests(directory)
            assert 1 <= len(logs) <= 36, (arm, name, len(logs))
            assert all(row["status"] == 200 and row["usage"] is not None for row in logs), (arm, name)
            assert all(row["thinking"] == "disabled" and row["max_output_tokens"] == 3072 for row in logs)
            assert episode["seconds"] >= 0
            if episode["case_wall_seconds"] is None:
                assert episode.get("recovered") and name == "swe-multilingual-fmtlib__fmt-3272" and arm == "ant-colony"
            else:
                assert episode["case_wall_seconds"] >= episode["seconds"]
            for index, row in enumerate(logs, 1):
                payload = json.loads((directory / f"request-{index:02d}.json").read_text())
                assert payload["model"] == "deepseek-flash" and payload["max_tokens"] == 3072
                assert payload["thinking"] == {"type": "disabled"}
                assert "temperature" not in payload and "top_p" not in payload
                timings.append((row["requested_at_utc"], 1))
                timings.append((row["utc"], -1))
            if arm in ("ant-checked", "ant-colony"):
                expected_workers = 1 if arm == "ant-checked" else 3
                assert episode["workers"] == expected_workers
                assert episode["calls"] == sum(episode["calls_by_worker"].values()) == len(logs)
                assert len(episode["calls_by_worker"]) == expected_workers
                events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
                assert not any(e["event"] == "model_error" for e in events)
                with sqlite3.connect((directory / "colony.sqlite3").resolve().as_uri() + "?mode=ro", uri=True) as db:
                    revision, calls = db.execute("SELECT revision, calls FROM state").fetchone()
                    assert calls == len(logs)
                    count = db.execute("SELECT count(*) FROM evidence").fetchone()[0]
                    assert count == episode["evidence_count"]
                cross_reads = 0
                for event in events:
                    if event["event"] != "model_replied":
                        continue
                    payload = json.loads((directory / f"request-{event['request']:02d}.json").read_text())
                    boards = [message["content"] for message in payload["messages"]
                              if message["role"] == "user" and message["content"].startswith('{"claimed_work":')]
                    board = json.loads(boards[-1])["shared_world"]
                    cross_reads += any(e["worker"] not in (0, event["worker"]) for e in board["evidence"])
                checks = [e["payload"] for e in events if e["event"] == "evidence" and e["kind"] == "public_check"]
                failed_names = {c["name"] for c in checks if c["status"] == "fail"}
                latest = {c["name"]: c["status"] for c in checks}
                commands = [e["payload"]["command"] for e in events
                            if e["event"] == "evidence" and e["kind"] == "observation"]
                colony_episodes.append(dict(arm=arm, case=name, participating_workers=sum(v > 0 for v in episode["calls_by_worker"].values()),
                                            handoffs=episode["handoffs"], requests_with_other_worker_evidence=cross_reads,
                                            public_check_runs=episode["public_check_runs"], environment_revision=revision,
                                            public_check_failures=sum(c["status"] == "fail" for c in checks),
                                            public_checks_recovered=sorted(n for n in failed_names if latest[n] == "pass"),
                                            registered_checks=sum(e["event"] == "evidence" and e["kind"] == "check_registered" for e in events),
                                            final_public_statuses=[c["status"] for c in episode["final_public_checks"]],
                                            repeated_exact_commands=len(commands) - len(set(commands)),
                                            resolved=grade["resolved"]))
            records.append(dict(arm=arm, case=name, resolved=grade["resolved"], requests=len(logs)))
        a = json.loads((OUTPUT / "ant-signals" / name / "request-01.json").read_text())
        b = json.loads((OUTPUT / "loopx-matched" / name / "request-01.json").read_text())
        assert a == b, name
        single = json.loads((OUTPUT / "ant-checked" / name / "request-01.json").read_text())
        colony = json.loads((OUTPUT / "ant-colony" / name / "request-01.json").read_text())
        assert single == colony, name
        current_protocol = json.loads((OUTPUT / "ant-signals" / name / "executor-protocol.json").read_text())
        previous_protocol = json.loads((historical[name] / "executor-protocol.json").read_text())
        assert current_protocol == previous_protocol, name
        assert len(set(images)) == 1, (name, images)
        matched.append(name)
    active = maximum = 0
    for moment, delta in sorted(timings, key=lambda x: (x[0], x[1])):
        active += delta
        maximum = max(maximum, active)
    assert maximum <= 3, maximum
    assert len(records) == 240
    assert len(matched) == 48
    aggregate = json.loads((OUTPUT / "aggregate.json").read_text())
    for arm in ARMS:
        assert sum(int(r["resolved"]) for r in records if r["arm"] == arm) == aggregate["groups"][arm]["resolved"]
    all_logs = [row for path in OUTPUT.glob("*/*/requests.jsonl") for row in requests(path.parent)]
    result = dict(passed=True, fresh_grades=len(records), protocols_matched_per_pair=len(matched),
                  historical_ant_initial_protocols_matched=len(matched), same_candidate_images_per_case=True,
                  source_files_verified=len(protocol["source_sha256"]), max_observed_upstream_concurrency=maximum,
                  provider_response_models=dict(Counter(row["model"] for row in all_logs)),
                  colony_episodes=colony_episodes, actual_api_usage=usage(all_logs),
                  process_metrics={arm: dict(
                      cases_with_multiple_workers=sum(r["participating_workers"] > 1 for r in colony_episodes if r["arm"] == arm),
                      cases_with_other_worker_evidence=sum(r["requests_with_other_worker_evidence"] > 0 for r in colony_episodes if r["arm"] == arm),
                      requests_with_other_worker_evidence=sum(r["requests_with_other_worker_evidence"] for r in colony_episodes if r["arm"] == arm),
                      total_handoffs=sum(r["handoffs"] for r in colony_episodes if r["arm"] == arm),
                      cases_with_recovered_public_check=sum(bool(r["public_checks_recovered"]) for r in colony_episodes if r["arm"] == arm),
                      cases_with_registered_checks=sum(r["registered_checks"] > 0 for r in colony_episodes if r["arm"] == arm),
                      hidden_failures_after_public_pass=sum(not r["resolved"] and bool(r["final_public_statuses"]) and
                                                          all(s == "pass" for s in r["final_public_statuses"])
                                                          for r in colony_episodes if r["arm"] == arm))
                                   for arm in ("ant-checked", "ant-colony")},
                  limitations=["One model attempt per task/arm; no repeat-run uncertainty estimate.",
                               "Per-task environment actions are serialized; workers hand off short work segments.",
                               "Public checks verify their declared scope and do not expose hidden correctness."])
    write_json(OUTPUT / "audit.json", result)
    print(json.dumps({k: v for k, v in result.items() if k not in ("colony_episodes", "actual_api_usage")}, ensure_ascii=False))


if __name__ == "__main__":
    validate()
