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

from .coordination_fixtures import read
from .coordination_models import frames, peak, yuan
from .coordination_stats import summarize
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
    seen_checks, ids = set(), {}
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
        if arm != "notes":
            assert "handoff_note" not in snapshot and request["sent_note_bytes"] == 0
        assert request["received_note_bytes"] == len(snapshot.get("handoff_note", "").encode())
        counters["notes_sent"] += request["sent_note_bytes"] > 0
        counters["notes_received"] += request["received_note_bytes"] > 0 and boards[-1] is saved["messages"][-1]
        counters["note_bytes"] += request["sent_note_bytes"]
    assert len(models) <= 1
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
                **{k: counters[k] for k in ("check_records", "same_revision_checks", "renewals",
                    "public_done_tail", "cross_requests", "notes_sent", "notes_received", "note_bytes",
                    "board_bytes", "missing_usage", "peak_calls")})


def audit(root, out, panels):
    rows, timings, protocols = [], [], {}
    for identity in panels:
        protocol = read(root / f"{identity}-protocol.json")
        assert f"{protocol['panel']}-{protocol['repeat']}" == identity
        for path, expected in protocol["source"].items():
            assert sha256((ROOT / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == expected, path
        protocols[identity] = protocol
        for name in sorted(protocol["cases"]):
            for arm in protocol["arms"]:
                directory = root / f"{identity}-{arm}" / name
                try:
                    rows.append(episode(directory, arm, protocol, timings))
                except Exception as exc:
                    raise RuntimeError(f"Audit failed at {identity}/{arm}/{name}") from exc
        print("Audited", identity, flush=True)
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
    write_json(out / "summary.json", summarize(rows))
    write_json(out / "audit.json", dict(episodes=len(rows), requests=len(timings) // 2, max_in_flight=maximum,
               peak_calls=sum(r["peak_calls"] for r in rows), missing_usage=sum(r["missing_usage"] for r in rows),
               total_tokens=sum(r["total_tokens"] for r in rows),
               estimated_yuan=round(sum(r["estimated_yuan"] for r in rows), 8),
               source_and_image_checks=True, protocol_sha256={k: sha256(
                   (root / f"{k}-protocol.json").read_bytes()).hexdigest() for k in protocols}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--panels", nargs="+", default=["development-1", "holdout-1", "holdout-2"])
    args = parser.parse_args()
    audit(args.root, args.out, args.panels)
