"""Offline design audit of frozen scores and the real Ant scheduling adapter.

Run from the project root with python -m benchmarks.audit_ant_design_dec05.
No model requests, candidate execution, Docker operations, or score changes.
"""

import csv
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from ant_swarm import Reply, run
from ant_swarm.leaderboard import FakeModel, leaderboard_task
from ant_swarm.world import read_events

from . import matched_executor_dec05 as matched


ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "runs/codex-deepseek-eval-20261205"
OUTPUT = ROOT / "runs/ant-design-review-20261205"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    replay = OUTPUT / ("replay-" + uuid4().hex[:10])
    replay.mkdir()
    with (FROZEN / "all48-case-metrics.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    by_arm = defaultdict(dict)
    for row in rows:
        by_arm[row["arm"]][row["case"]] = row
        grade = read_json(Path(row["source_directory"]) / "grade.json")
        assert int(grade["resolved"]) == int(row["resolved"])
    assert len(rows) == 240
    assert all(len(cases) == 48 for cases in by_arm.values())

    ant_cases = by_arm["ant-signals"]
    totals = {
        arm: {"passed": sum(int(row["resolved"]) for row in cases.values()), "scored": len(cases)}
        for arm, cases in by_arm.items()
    }
    pairs = {}
    for arm, cases in by_arm.items():
        if arm == "ant-signals":
            continue
        counts = Counter((int(ant_cases[name]["resolved"]), int(row["resolved"]))
                         for name, row in cases.items())
        pairs[arm] = {f"ant_{ant}_other_{other}": counts[ant, other]
                      for ant, other in ((1, 1), (1, 0), (0, 1), (0, 0))}

    failures = []
    for name, row in ant_cases.items():
        if int(row["resolved"]):
            continue
        source = Path(row["source_directory"])
        episode = read_json(source / "episode.json")
        grade = read_json(source / "grade.json")
        failures.append({"case": name, "benchmark": row["benchmark"], "source": str(source),
                         "status": episode["status"], "calls": episode["calls"],
                         "contract_error": grade.get("diagnostics", {}).get("contract_error", False)})

    schedulers = []
    for path in sorted(FROZEN.glob("ant-scheduler-*/world.sqlite3")):
        events = list(read_events(path))
        claims = [event for event in events if event["event"] == "claimed"]
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            contents = {name: json.loads(content) for name, content in
                        db.execute("SELECT name, content FROM artifacts")}
        assert len(claims) == len({event["target"] for event in claims}) == 6
        assert all(set(event["versions"]) == {event["target"]} for event in claims)
        schedulers.append({"source": str(path), "events": dict(Counter(e["event"] for e in events)),
                           "claim_dependency_counts": [len(e["versions"]) - 1 for e in claims],
                           "delivered_episode_statuses": dict(Counter(c["status"] for c in contents.values()))})

    protocols = []
    fresh = sorted(p.name for p in (FROZEN / "ant-signals").iterdir() if p.is_dir())
    for name in fresh:
        ant_protocol = read_json(FROZEN / "ant-signals" / name / "executor-protocol.json")
        loop_protocol = read_json(FROZEN / "loopx-matched" / name / "executor-protocol.json")
        assert ant_protocol == loop_protocol
        protocols.append({"case": name, "identical": True, "sha256": ant_protocol["sha256"]})
    assert len(protocols) == 12

    # Replay an actual failed episode through the unmodified scheduling function.
    # The hidden grade is recorded only in this audit and never supplied to Task.check.
    name = "swe-multilingual-burntsushi__ripgrep-2209"
    saved_episode = read_json(FROZEN / "ant-signals" / name / "episode.json")
    saved_grade = read_json(FROZEN / "ant-signals" / name / "grade.json")
    with patch.object(matched, "OUTPUT", replay), patch.object(
        matched, "episode", return_value=Reply(json.dumps({"content": saved_episode}), model="offline-replay")
    ) as episode_mock:
        delivery = matched.ant([name], suite=None)
    assert episode_mock.call_count == 1
    assert saved_episode["status"] == "call_budget_exhausted" and not saved_grade["resolved"]
    assert delivery["status"] == "passed" and delivery["commits"] == 1 and not delivery["pending"]

    leaderboard = {}
    for strategy in ("fixed", "signals"):
        leaderboard[strategy] = run(leaderboard_task(), FakeModel(), replay / ("leaderboard-" + strategy),
                                    strategy=strategy, workers=3, max_calls=12)
        assert leaderboard[strategy]["status"] == "passed"
        assert leaderboard[strategy]["stale"] == 1

    syntax = {}
    for arm in ("ant-signals", "mini-swe-native"):
        source = Path(by_arm[arm]["bird-295"]["source_directory"]) / "candidate-files/solution.py"
        try:
            compile(source.read_text(encoding="utf-8"), str(source), "exec")
        except SyntaxError as exc:
            syntax[arm] = {"compiles": False, "line": exc.lineno, "error": exc.msg, "source": str(source)}
        else:
            syntax[arm] = {"compiles": True, "source": str(source)}
    assert not syntax["ant-signals"]["compiles"] and syntax["mini-swe-native"]["compiles"]

    result = {
        "scope": "Offline audit; these are observations and protocol probes, not a new LLM comparison.",
        "scored_rows_reconciled": len(rows), "totals": totals, "paired_outcomes": pairs,
        "ant_failure_statuses": dict(Counter(case["status"] for case in failures)),
        "ant_failures": failures, "fresh_schedulers": schedulers, "fresh_matched_protocols": protocols,
        "failed_delivery_probe": {"episode_status": saved_episode["status"],
                                  "hidden_resolved": saved_grade["resolved"], "scheduler_summary": delivery,
                                  "meaning": "The adapter closes a candidate-delivery signal after any nonempty report; passed is a scheduler status."},
        "leaderboard_replays": leaderboard, "bird_295_syntax_probe": syntax,
        "replay_directory": str(replay), "new_llm_requests": 0,
    }
    (OUTPUT / "audit.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"totals": totals, "ant_failure_statuses": result["ant_failure_statuses"],
                      "failed_delivery_probe": result["failed_delivery_probe"],
                      "leaderboard_recovery_rounds": {s: r["recovery_rounds"] for s, r in leaderboard.items()},
                      "audit_path": str(OUTPUT / "audit.json")}, ensure_ascii=False))


if __name__ == "__main__":
    audit()
