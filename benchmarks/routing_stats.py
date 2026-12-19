"""Aggregate matched routing trials. Public CSV contains no prompts or model outputs."""

import argparse
import csv
import json
from hashlib import sha256
from pathlib import Path


def read(path):
    return json.loads(path.read_bytes())


def collect(root):
    from .routing_trial import ARMS

    for case in read(root / "cases.json"):
        name = case["name"]
        scores = read(root / "scores" / (name + ".json"))
        seen = {}
        answers = {}
        for arm in [*ARMS, "first"]:
            row = read(root / "arms" / name / (arm + ".json"))
            steps = [read(root / "samples" / name / (ref + ".json")) for ref in row["requests"]]
            assert all(s["model"] == "gpt-6.1-sol" for s in steps)
            assert len(steps) == row["calls"]
            key = sha256(row["answer"].encode()).hexdigest()
            routes = row["routes"]
            signature = ",".join(k + ("+" if r["inline"] else "-") for k, r in routes.items())

            def usage(field, steps=steps):
                return sum(s["usage"][field] for s in steps)

            yield dict(
                task=name,
                domain=case["kind"],
                arm=arm,
                solved=int(scores[key]),
                candidate=answers.setdefault(key, len(answers) + 1),
                reason=row["reason"],
                decision=row["decision"],
                calls=len(steps),
                reads=row["reads"],
                route=signature,
                transfer=row["transfer"],
                tokens=usage("total_tokens"),
                inputs=usage("prompt_tokens"),
                cached=usage("prompt_cache_hit_tokens"),
                outputs=usage("completion_tokens"),
                seconds=round(sum(s["seconds"] for s in steps), 3),
                samples="/".join(str(seen.setdefault(ref, len(seen) + 1)) for ref in row["requests"]),
                per_call="/".join(str(s["usage"]["total_tokens"]) for s in steps),
            )


def summarize(rows):
    grouped, samples, candidates = {}, {}, {}
    for r in rows:
        g = grouped.setdefault(r["arm"], {})
        assert r["task"] not in g
        g[r["task"]] = r
        assert int(r["calls"]) == 1 if r["arm"] == "first" else 2 <= int(r["calls"]) <= 4
        assert int(r["inputs"]) + int(r["outputs"]) == int(r["tokens"])
        requests, tokens = r["samples"].split("/"), list(map(int, r["per_call"].split("/")))
        assert len(requests) == len(tokens) == int(r["calls"]) and sum(tokens) == int(r["tokens"])
        for req, t in zip(requests, tokens):
            assert samples.setdefault((r["task"], req), t) == t
        assert candidates.setdefault((r["task"], r["candidate"]), r["solved"]) == r["solved"]
    full = grouped["full"]
    result = {}
    for arm, tasks in grouped.items():
        assert tasks.keys() == full.keys()
        by_domain = {}
        for domain in ("code", "sql", "ledger", "schedule"):
            panel = [r for r in tasks.values() if r["domain"] == domain]
            assert len(panel) == 6
            by_domain[domain] = {k: sum(int(r[k]) for r in panel) for k in ("solved", "calls", "tokens")}
        delta = {k: int(full[k]["solved"]) - int(tasks[k]["solved"]) for k in full}
        total = {
            k: sum(int(r[k]) for r in tasks.values())
            for k in ("solved", "calls", "reads", "transfer", "tokens", "inputs", "cached", "outputs")
        }
        total["seconds"] = round(sum(float(r["seconds"]) for r in tasks.values()), 3)
        result[arm] = dict(
            **total,
            early=sum(r["reason"] in ("agreement", "only_valid") for r in tasks.values()),
            domains=by_domain,
            full_wins=[k for k in delta if delta[k] > 0],
            full_losses=[k for k in delta if delta[k] < 0],
            changed_artifacts=sum(full[k]["candidate"] != tasks[k]["candidate"] for k in tasks),
            changed_routes=sum(full[k]["route"] != tasks[k]["route"] for k in tasks),
        )
    return dict(
        n=len(full),
        unique_calls=len(samples),
        unique_tokens=sum(samples.values()),
        distinct_artifacts=len(candidates),
        arms=result,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--runs", type=Path)
    source.add_argument("--metrics", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.metrics:
        with args.metrics.open(encoding="utf8", newline="") as f:
            records = list(csv.DictReader(f))
    else:
        records = list(collect(args.runs))
        with (args.out / "cases.csv").open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    (args.out / "summary.json").write_text(json.dumps(summarize(records), indent=2) + "\n", encoding="utf8")
