"""Retrospective evidence retrieval coverage under the same per-claim UTF-8 limits."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from ant_swarm.traces import pack_receipts, view, wire_size
from .usable_agents import write_json


def replay(directory, tokenizer=None):
    records = []
    counts = Counter()
    requests = 0
    for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if event["event"] == "evidence":
            records.append(event)
        elif event["event"] == "claimed":
            job = {key: event[key] for key in ("signal", "evidence", "revision")}
            args = records, job, event["worker"], 36 - requests
            fixed = view(*args)
            packed = view(*args, pack=True)
            original = fixed["shared_world"]["evidence"]
            recent = packed["shared_world"]["evidence"]
            raw = {r["id"]: r["payload"] for r in records}
            # Alternative estimate: same byte sharing algorithm but prioritize smaller records.
            by_size = sorted(original, key=lambda r: wire_size(raw[r["id"]]), reverse=True)
            small = pack_receipts(by_size, records, job["evidence"])
            small.sort(key=lambda r: r["id"])
            layouts = {"uniform": original, "small_first": small, "recent_first": recent}
            if tokenizer:
                def count(text):
                    return len(tokenizer.encode(text, add_special_tokens=False).ids)

                guarded = view(*args, pack=True, count_tokens=count)
                layouts["token_guarded"] = guarded["shared_world"]["evidence"]
                sizes = {}
                for name, items in layouts.items():
                    packet = {**fixed, "shared_world": {**fixed["shared_world"], "evidence": items}}
                    text = json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
                    sizes[name] = count(text)
                    counts[name + "_claim_tokens"] += sizes[name]
                    counts[name + "_token_increases"] += sizes[name] > sizes["uniform"]
                assert sizes["token_guarded"] <= sizes["uniform"]
            full = {}
            for name, items in layouts.items():
                assert wire_size(items) <= wire_size(original)
                assert [r["id"] for r in items] == [r["id"] for r in original]
                for before, after in zip(original, items):
                    if not before["worker"] or before["id"] == job["evidence"] or not before.get("truncated"):
                        assert before == after
                    if before["worker"]:
                        for field in ("command", "output"):
                            actual = raw[before["id"]][field]
                            if before[field] == actual or not after.get("truncated"):
                                assert after[field] == actual
                        counts[name + "_complete_actions"] += not after.get("truncated", False)
                        counts[name + "_shortened_previews"] += (before != after and after.get("truncated", False))
                full[name] = {r["id"] for r in items if not r.get("truncated")}
                counts[name + "_receipt_bytes"] += wire_size(items)
            counts["claims"] += 1
            counts["action_previews"] += sum(bool(r["worker"]) for r in original)
        elif event["event"] == "model_replied":
            requests += 1
        elif event["event"] == "evidence_read":
            ids = set(event["ids"])
            external = {i for i in ids if records[i - 1]["kind"] == "observation"
                        and records[i - 1]["worker"] != event["worker"]}
            if not external:
                continue
            counts["reads_involving_external_actions"] += 1
            counts["requested_external_actions"] += len(external)
            for name, complete in full.items():
                counts[name + "_requested_actions_complete"] += len(external & complete)
                counts[name + "_all_requested_ids_complete"] += ids <= complete
    return dict(counts)


def main(previous, current, out, tokenizer_path=None):
    groups = {
        "archived": [previous / "ant-colony"],
        "new": [current / ("development-1-" + a) for a in ("legacy", "traces", "notes", "adaptive")],
    }
    report = {}
    tokenizer = None
    if tokenizer_path:
        import tokenizers
        tokenizer = tokenizers.Tokenizer.from_file(str(tokenizer_path))
        report["tokenizer"] = dict(version=tokenizers.__version__, sha256=sha256(tokenizer_path.read_bytes()).hexdigest(),
                                   unit="Tokens of a single current claim, excluding chat template and private history")
    for name, roots in groups.items():
        cases = {d.name + "/" + p.parent.name: replay(p.parent, tokenizer)
                 for d in roots for p in sorted(d.glob("*/events.jsonl"))
                 if not p.parent.name.startswith("intercode-")
                 and (name == "archived" or p.parent.name.startswith(("scienceworld-", "appworld-")))}
        totals = Counter()
        for counts in cases.values():
            totals.update(counts)
        report[name] = dict(trajectories=len(cases), totals=dict(totals), cases=cases)
        print(name, len(cases), dict(totals))
    write_json(out, report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, help="Local tokenizer.json for the optional token comparison")
    args = parser.parse_args()
    main(args.previous, args.current, args.out, args.tokenizer)
