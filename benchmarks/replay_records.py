"""Reconstruct measured claims on frozen traces, with no command execution or model calls."""

import argparse
from collections import Counter, defaultdict
from functools import lru_cache, partial
from hashlib import sha256
import json
from pathlib import Path

from ant_swarm import traces
from .coordination_models import frames


def events(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        yield json.loads(line)


def rows_for_case(directory):
    """Reproject the same historical actions and claim order across formats."""
    rows = []
    calls = 0
    for event in events(directory / "events.jsonl"):
        if event["event"] == "evidence" and event["kind"] in ("observation", "public_check"):
            rows.append(event)
        elif event["event"] == "claimed":
            job = {k: event[k] for k in ("signal", "evidence", "revision")}
            yield rows, job, event["worker"], 36 - calls
        elif event["event"] == "model_replied":
            calls += 1


def cross_domain(directory, count):
    counts = Counter()
    for args in rows_for_case(directory):
        view = traces.view(*args)
        original = traces.encode_json(view)
        text = traces.encode_records(view)
        assert traces.decode_records(text) == view
        counts["claims"] += 1
        counts["json_tokens"] += count(original)
        counts["record_tokens"] += count(text)
        counts["increased"] += count(text) > count(original)
        # Check both limits on the actual wire representation, not a JSON approximation.
        packed = traces.view(*args, pack=True, count_tokens=count, encode=traces.encode_records)
        data = traces.encode_records(packed)
        assert traces.decode_records(data) == packed
        assert len(data.encode()) <= len(text.encode()) and count(data) <= count(text)
        counts["packed_tokens"] += count(data)
    return counts


def compare(directory, count):
    """Count message bodies, including the format instructions, in each worker's own history."""
    def size(m):
        return count(m.get("content") or "") + sum(
            count(t["function"]["name"]) + count(t["function"]["arguments"]) for t in m.get("tool_calls", []))

    variants = ("json", "records_only", "records")
    stats = {name: Counter() for name in variants}
    histories = defaultdict(dict)
    steps = 0
    renew, new = False, False
    previous = None
    for event in events(directory / "events.jsonl"):
        if event["event"] == "routing":
            renew = event["reason"] == "fresh_action"
        if event["event"] == "claimed":
            worker = event["worker"]
            new = True
        if event["event"] not in ("model_replied", "model_error"):
            continue
        steps += 1
        req = json.loads((directory / f"request-{steps:02d}.json").read_text(encoding="utf-8"))
        actual = req["messages"]
        board, = frames(actual)
        if new:
            assert board is actual[-1]
            snapshot = json.loads(board["content"])
        for variant in variants:
            c = stats[variant]
            old = histories[variant].get(worker, [])
            private = [m for m in actual if m is not board]
            if variant != "json":
                private[0] = dict(private[0], content=private[0]["content"] + traces.RECORD_PROTOCOL)
            old_frames = frames(old)
            prior_private = [m for m in old if m not in old_frames]
            assert prior_private == private[:len(prior_private)]
            history = old + private[len(prior_private):]
            if new:
                base = previous if variant == "records" and renew else None
                encode = traces.encode_json if variant == "json" else partial(traces.encode_records, previous=base)
                traces.present(history, snapshot, encode=encode, retain_base=base is not None)
                text = history[-1]["content"]
                if variant != "json":
                    decoded = None
                    for stored in frames(history):
                        decoded = traces.decode_records(stored["content"], decoded)
                    assert decoded == snapshot
                    c["kept_ids"] += len(json.loads(text.partition("\n")[0]).get("keep", []))
                c["claims"] += 1
                c["published"] += count(text)
                c["return_claims"] += bool(old)
                c["retained_prefix"] += bool(old) and history[:len(old)] == old
            if variant == "json":
                assert history == actual
            active = frames(history)
            assert len(active) <= 2 and [m for m in history if m not in active] == private
            start = next((j for j, (a, b) in enumerate(zip(old, history)) if a != b), min(len(old), len(history)))
            c["requests"] += 1
            c["boards_in_history"] += sum(size(m) for m in active)
            c["input_bodies"] += sum(size(m) for m in history)
            c["suffix_bodies"] += sum(size(m) for m in history[start:])
            histories[variant][worker] = history
        previous, new = snapshot, False
    return stats


def main(args):
    import tokenizers
    tokenizer = tokenizers.Tokenizer.from_file(str(args.tokenizer))

    @lru_cache(maxsize=3000)
    def count(text):
        return len(tokenizer.encode(text, add_special_tokens=False).ids)

    doc = Path(__file__).resolve().parents[1] / "docs/evaluation/coordination"
    cases = json.loads((doc / "protocol.json").read_text(encoding="utf-8"))["panels"]["development"]
    report = {
        "tokenizer": dict(version=tokenizers.__version__, sha256=sha256(args.tokenizer.read_bytes()).hexdigest()),
        "method": ("Frozen model actions. Count content strings, tool names and argument strings separately, "
                   "excluding message wrappers and tool schemas. Suffix starts at the first changed message "
                   "relative to the preceding request in the same worker. This does not measure a provider cache."),
    }
    for arm in ("traces", "adaptive"):
        root = args.current / ("development-1-" + arm)
        results = {name: compare(root / name, count) for name, case in cases.items()
                   if case["benchmark"] in ("scienceworld", "appworld")}
        total = defaultdict(Counter)
        for result in results.values():
            for variant, values in result.items():
                total[variant].update(values)
                total[variant]["cases_larger"] += values["input_bodies"] > result["json"]["input_bodies"]
                total[variant]["cases_shorter_suffix"] += values["suffix_bodies"] < result["json"]["suffix_bodies"]
        print(arm, len(results), json.dumps(total))
        report[arm] = dict(totals=total, cases=results)
    older = {name: cross_domain(args.previous / "ant-colony" / name, count) for name in cases}
    groups = defaultdict(Counter)
    for name, values in older.items():
        groups[cases[name]["benchmark"]].update(values)
        groups["all"].update(values)
    print("archived", len(older), dict(groups["all"]))
    report["archived_claims_only"] = dict(totals=groups, cases=older)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    main(parser.parse_args())
