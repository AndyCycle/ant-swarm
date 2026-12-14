"""Verify each scored run against its protocol, then export only numeric metrics and public IDs."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess

from .coordination_fixtures import read
from .coordination_models import frames, peak, yuan
from .coordination_stats import progress_summary, summarize
from .usable_agents import ROOT, write_json


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def episode(directory, arm, protocol, timings):
    meta = protocol["cases"][directory.name]
    report = read(directory / "episode.json")
    grade = read(directory / "grade.json")
    env = read(directory / "environment.json")
    assert grade["benchmark"] == meta["benchmark"] and grade["task_id"] == meta["task_id"]
    assert env["image_id"] == meta["image_id"] and env.get("backend_image_id") == meta["backend_image_id"]
    assert report["arm"] == arm and report["workers"] == (1 if arm == "solo" else 3)
    assert report["coordination"] == (arm if arm in ("adaptive", "legacy") else "traces")
    assert 0 <= report["seconds"] <= report["case_wall_seconds"]
    events = lines(directory / "events.jsonl")
    requests = lines(directory / "requests.jsonl")
    assert 1 <= len(requests) == report["calls"] == sum(report["calls_by_worker"].values()) <= protocol["max_requests"]
    assert len(list(directory.glob("request-*.json"))) == len(requests)
    with closing(sqlite3.connect((directory / "colony.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("SELECT calls FROM state").fetchone()[0] == report["calls"]
        assert db.execute("SELECT count(*) FROM evidence").fetchone()[0] == report["evidence_count"]
    seen_checks, ids, commands = set(), {}, set()
    worker = None
    active, worker_order = {}, []
    counters = Counter()
    done = False
    for event in events:
        kind = event["event"]
        if kind == "claimed":
            worker = event["worker"]
        elif kind == "evidence":
            assert event["id"] not in ids
            ids[event["id"]] = (event["worker"], event["kind"])
            if event["kind"] == "observation":
                command = event["payload"]["command"]
                counters["repeat_commands"] += command in commands
                commands.add(command)
            elif event["kind"] == "finding":
                counters["findings"] += 1
            if event["kind"] == "public_check":
                data = event["payload"]
                key = event["revision"], data["name"]
                counters["check_records"] += 1
                counters["same_revision_checks"] += key in seen_checks
                seen_checks.add(key)
                if data["name"] == "public-task-state":
                    done |= json.loads(data["output"])["observation"]["done"]
            if arm != "legacy":
                assert event["kind"] != "finding"
        elif kind == "model_replied":
            assert worker == event["worker"]
            worker_order.append(worker)
            active[event["request"]] = (worker, len(ids))
            counters["public_done_tail"] += done
        elif kind == "evidence_read":
            counters["full_reads"] += 1
            counters["external_reads"] += any(ids[i][0] not in (0, event["worker"]) for i in event["ids"])
        elif kind == "routing":
            counters["renewals"] += event["reason"] == "fresh_action"
    assert len(active) == len(requests) - int(report["status"] == "model_error")
    if arm != "legacy":
        assert not counters["public_done_tail"]
    usage = Counter()
    fee = 0
    models = set()
    for index, request in enumerate(requests, 1):
        assert request["request"] == index
        began = datetime.fromisoformat(request["requested_at_utc"])
        ended = datetime.fromisoformat(request["utc"])
        timings.extend([(began, 1), (ended, -1)])
        assert peak(began) == request["peak"]
        counters["peak_calls"] += request["peak"]
        saved = read(directory / f"request-{index:02d}.json")
        assert saved["model"] == protocol["model"] and saved["max_tokens"] == protocol["max_output_tokens"]
        assert saved["thinking"] == {"type": "disabled"} and saved["tool_choice"] == "required"
        assert "temperature" not in saved and "top_p" not in saved
        assert sha256(saved["messages"][1]["content"].encode()).hexdigest() == meta["instruction_sha256"]
        boards = frames(saved["messages"])
        assert boards and request["board_bytes"] == sum(len(b["content"].encode()) for b in boards)
        counters["board_bytes"] += request["board_bytes"]
        if request["usage"] is None:
            counters["missing_usage"] += 1
            assert index == len(requests) and report["status"] == "model_error"
            continue
        models.add(request["model"])
        assert request["status"] == "ok"
        usage.update(request["usage"])
        charge = yuan(request["usage"], request["peak"])
        assert charge == request["estimated_yuan"]
        fee += charge
        current, last_id = active[index]
        snapshot = json.loads(boards[-1]["content"])
        rows = snapshot["shared_world"]["evidence"]
        if arm != "legacy":
            assert len(boards) == 1
            tools = {t["function"]["name"] for t in saved["tools"]}
            assert "publish_evidence" not in tools and ("get_evidence" in tools) == (arm != "checks")
            assert all(0 < r["id"] <= last_id and ids[r["id"]][0] == r["worker"] and
                       ids[r["id"]][1] in ("observation", "public_check") for r in rows)
            ref = snapshot["claimed_work"]["evidence"]
            assert ref is None or any(r["id"] == ref for r in rows)
        external = any(r["worker"] not in (0, current) for r in rows)
        counters["cross_requests"] += external
        if arm == "checks":
            assert not external
        note_schema = any("handoff_note" in t["function"]["parameters"].get("required", []) for t in saved["tools"])
        reminder = saved["messages"][-1]["role"] == "user" and "Include a nonempty handoff_note" in saved["messages"][-1]["content"]
        counters["note_schema_calls"] += note_schema
        counters["note_reminders"] += reminder
        if arm != "notes":
            assert not note_schema and not reminder
            assert "handoff_note" not in snapshot and request["sent_note_bytes"] == 0
        assert request["received_note_bytes"] == len(snapshot.get("handoff_note", "").encode())
        counters["notes_sent"] += request["sent_note_bytes"] > 0
        counters["notes_received"] += request["received_note_bytes"] > 0 and boards[-1] is saved["messages"][-1]
        counters["note_bytes"] += request["sent_note_bytes"]
    assert len(models) <= 1
    passed = bool(report["final_public_checks"]) and all(c["status"] == "pass" for c in report["final_public_checks"])
    return dict(panel=protocol["panel"], repeat=protocol["repeat"], benchmark=meta["benchmark"],
                case=directory.name, arm=arm, resolved=int(grade["resolved"]), status=report["status"],
                calls=report["calls"], active_workers=sum(i > 0 for i in report["calls_by_worker"].values()),
                terminal_calls=report["terminal_calls"], check_runs=report["public_check_runs"],
                handoffs=sum(a != b for a, b in zip(worker_order, worker_order[1:])),
                seconds=report["seconds"], case_wall_seconds=report["case_wall_seconds"],
                model_seconds=report["model_client_seconds"], tool_seconds=report["tool_seconds"],
                model=next(iter(models), ""), prompt_tokens=usage["prompt_tokens"],
                completion_tokens=usage["completion_tokens"], total_tokens=usage["total_tokens"],
                cache_hit=usage["prompt_cache_hit_tokens"], cache_miss=usage["prompt_cache_miss_tokens"],
                estimated_yuan=round(fee, 8),
                all_public_pass=int(passed), hidden_failure_after_pass=int(passed and not grade["resolved"]),
                **{k: counters[k] for k in ("check_records", "same_revision_checks", "renewals",
                    "public_done_tail", "cross_requests", "notes_sent", "notes_received", "note_bytes",
                    "note_schema_calls", "note_reminders", "repeat_commands", "findings", "full_reads", "external_reads",
                    "board_bytes", "missing_usage", "peak_calls")})


def audit(root, out, panels, *, complete_blocks=False, source_commit=None, available=False):
    rows, timings, protocols, coverage = [], [], {}, {}
    amendment = read(root / "amendment.json") if (root / "amendment.json").exists() else None
    for identity in panels:
        file = root / f"{identity}-protocol.json"
        protocol = read(file)
        assert f"{protocol['panel']}-{protocol['repeat']}" == identity
        prior = None
        if amendment:
            old = root / "protocol-before-note" / file.name
            assert sha256(file.read_bytes()).hexdigest() == amendment["updated_protocol_sha256"][file.stem]
            assert sha256(old.read_bytes()).hexdigest() == amendment["prior_protocol_sha256"][file.stem]
            prior = read(old)
            changed = "benchmarks/coordination_models.py"
            original = subprocess.check_output(["git", "show", amendment["before_commit"] + ":" + changed], cwd=ROOT)
            assert sha256(original).hexdigest() == prior["source"][changed]
            assert {**prior, "source": {**prior["source"], changed: protocol["source"][changed]}} == protocol
        for path, expected in protocol["source"].items():
            content = (subprocess.check_output(["git", "show", f"{source_commit}:{path}"], cwd=ROOT)
                       if source_commit else (ROOT / path).read_bytes())
            assert sha256(content.replace(b"\r\n", b"\n")).hexdigest() == expected, path
        protocols[identity] = protocol
        names = set(protocol["cases"])
        if complete_blocks:
            names = set()
            size = len(protocol["arms"])
            for offset in range(0, len(protocol["waves"]), size):
                block = protocol["waves"][offset:offset + size]
                if all((root / f"{identity}-{a}" / n / "grade.json").exists() for wave in block for a, n in wave):
                    names.update(n for wave in block for _, n in wave)
        if available:
            names = {n for n in names if any((root / f"{identity}-{a}" / n / "grade.json").exists()
                                             for a in protocol["arms"])}
        coverage[identity] = {"planned_tasks": len(protocol["cases"]), "audited_tasks": len(names)}
        start = len(rows)
        for name in sorted(names):
            for arm in protocol["arms"]:
                directory = root / f"{identity}-{arm}" / name
                if available and not (directory / "grade.json").exists():
                    continue
                try:
                    initial = bool(amendment and identity == "development-1" and [arm, name] in amendment["first_wave"])
                    row = episode(directory, arm, prior if initial else protocol, timings)
                    row["initial_wave"] = int(initial)
                    assert row["note_reminders"] == (0 if initial else row["note_schema_calls"])
                    rows.append(row)
                except Exception as exc:
                    raise RuntimeError(f"Audit failed at {identity}/{arm}/{name}") from exc
        if available:
            coverage[identity]["audited_episodes"] = len(rows) - start
        print("Audited", identity, coverage[identity], flush=True)
    active = maximum = 0
    for _, delta in sorted(timings):
        active += delta
        maximum = max(active, maximum)
    assert active == 0 and maximum <= 3
    assert len({r["model"] for r in rows if r["model"]}) == 1
    out.mkdir(parents=True, exist_ok=True)
    with (out / "case-metrics.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    write_json(out / "summary.json", progress_summary(rows) if available else summarize(rows))
    write_json(out / "audit.json", dict(coverage=coverage, episodes=len(rows), requests=len(timings) // 2, max_in_flight=maximum,
               peak_calls=sum(r["peak_calls"] for r in rows), missing_usage=sum(r["missing_usage"] for r in rows),
               total_tokens=sum(r["total_tokens"] for r in rows),
               estimated_yuan=round(sum(r["estimated_yuan"] for r in rows), 8),
               source_and_image_checks=True, source_commit=source_commit,
               original_wave_episodes=sum(r["initial_wave"] for r in rows),
               protocol_sha256={k: sha256(
                   (root / f"{k}-protocol.json").read_bytes()).hexdigest() for k in protocols}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--source-commit", help="Check the frozen benchmark code from this Git revision")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--available", action="store_true",
                      help="Audit all graded runs. Only compare tasks completed by every arm in each round")
    mode.add_argument("--complete-blocks", action="store_true",
                        help="For interrupted runs, include all six arms of every complete six-task block")
    parser.add_argument("--panels", nargs="+", default=["development-1", "holdout-1", "holdout-2"])
    args = parser.parse_args()
    audit(args.root, args.out, args.panels, complete_blocks=args.complete_blocks,
          source_commit=args.source_commit, available=args.available)
