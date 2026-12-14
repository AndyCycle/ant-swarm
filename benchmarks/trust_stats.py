"""Publish content-free per-case metrics or recompute the matched ablations offline."""
import argparse
import csv
import json
from pathlib import Path


def collect(root, archive):
    from .trust_trial import OUTPUT, POLICIES, contract, digest, jobs, suite, trust
    for i, name, case, path, draft in jobs(archive):
        home = root / name
        scores = suite.read(home / "scores.json")
        refs = suite.read(home / "reference.json")
        inbox = suite.read(home / "inbox.json")
        archived_conflict = int(suite.read(OUTPUT / "feedback" / name / "diagnostic.json")["exit"] != 0)
        initial = suite.read(path / "colony-summary.json")
        events = map(json.loads, (path / "events.jsonl").read_bytes().splitlines())
        usage = [e["usage"] for e in events if e["event"] == "model_replied"]
        assert len(usage) == initial["calls"]
        first = suite.read(home / "first.json")
        check = home / "first-check.json"
        changed = check.exists() and suite.read(check)["exit"] == 0
        v1 = first["answer"]["source"] if changed else draft
        spec = contract(case)

        def observations(code, a, b):
            def observation(script):
                key = digest(json.dumps([code, script]))
                return suite.read(home / ("exec-" + key + ".json"))
            return {k: {s: observation(probes[s]) for s in trust.SLOTS}
                    for k, probes in [("a", a), ("b", b)]}

        ids = {}
        delivered = {}
        for arm in ["draft", "spec", *POLICIES]:
            grade = scores[arm]
            t = grade["tests"]
            assert grade["task_id"] == case["task_id"] and not grade["oracle"]
            assert grade["verifier_exit"] == 0 and "status" not in t
            assert t["passed"] + t["failed"] + t["errors"] + t["skipped"] == t["tests"] > 0
            calls = usage.copy()
            seconds = initial["seconds"]
            count = conflict = 0
            early = present = persistent = cleared = emerged = 0
            status = arm
            last = 0
            last_tokens = 0
            code = draft
            if arm == "spec":
                code = v1
                calls.append(first["usage"])
                seconds += first["seconds"] + (suite.read(check)["seconds"] if check.exists() else 0)
            elif arm in POLICIES:
                result = suite.read(home / "arms" / (arm + ".json"))
                reqs = result["requests"]
                calls.extend(result["usage"])
                seconds += sum(suite.read(home / (r + ".json"))["seconds"] for r in reqs)
                seconds += sum(result["executions"].values())
                status, code = result["status"], result["source"]
                last = ids.setdefault(reqs[-1], len(ids) + 1)
                last_tokens = result["usage"][-1]["total_tokens"]
                a, b = result["tests"]
                policy = POLICIES[arm]
                old = trust.failures(policy, spec, a, b, observations(draft, a, b))
                now = trust.failures(policy, spec, a, b, observations(v1, a, b))
                early, present = len(old), len(now)
                persistent = len(old & now) if changed else 0
                cleared, emerged = len(old - now), len(now - old)
                for item in result["signals"]:
                    count += 1
                    s = next(s for s in trust.SLOTS if result["tests"][0][s] == item["script"]
                             and result["tests"][0][s + "_quote"] == item["requirement"])
                    conflict += int(bool(refs["a"][s]["exit"] or
                                    (POLICIES[arm].cross and refs[reqs[2]][s]["exit"])))
            yield dict(panel="old" if i < 12 else "extra", task=case["task_id"], arm=arm,
                       version=delivered.setdefault(code, len(delivered)), request=last, status=status,
                       last_tokens=last_tokens, inbox=inbox.get(arm, 0), prior_conflict=archived_conflict,
                       ref_a=sum(int(r["exit"] != 0) for r in refs["a"].values()),
                       ref_b=sum(int(r["exit"] != 0) for r in refs["b"].values()),
                       ref_self=sum(int(r["exit"] != 0) for r in refs["self"].values()),
                       early=early, present=present, persistent=persistent, cleared=cleared, emerged=emerged,
                       signals=count, conflicts=conflict, solved=int(grade["resolved"]),
                       tests=t["tests"], passed=t["passed"], calls=len(calls),
                       tokens=sum(c["total_tokens"] for c in calls), inputs=sum(c["prompt_tokens"] for c in calls),
                       cached=sum(c["prompt_cache_hit_tokens"] for c in calls), seconds=round(seconds, 3))


def summarize(rows):
    data = {}
    for r in rows:
        arm = data.setdefault(r["arm"], {})
        assert r["task"] not in arm
        arm[r["task"]] = r
    assert set(data) == {"draft", "spec", "solo", "raw", "T", "X", "P", "TX", "TP", "XP", "TXP"}
    report = {}
    for key, tasks in data.items():
        assert tasks.keys() == data["draft"].keys()
        reference = data["spec"]
        for task, r in tasks.items():
            extra = {"draft": 0, "spec": 1}.get(key, 4)
            assert int(r["calls"]) == int(data["draft"][task]["calls"]) + extra <= 36
            assert 0 <= int(r["passed"]) <= int(r["tests"])
            assert 0 <= int(r["conflicts"]) <= int(r["signals"]) <= 2
            if key not in ("draft", "spec"):
                assert int(r["signals"]) == int(r["persistent"] if "P" in key or key == "solo" else r["present"])
        def total(field):
            return sum(int(r[field]) for r in tasks.values())
        def positive(task):
            return int(tasks[task]["signals"]) > 0
        def solved(task):
            return bool(int(reference[task]["solved"]))
        report[key] = dict(n=len(tasks), **{f: total(f) for f in (
            "solved", "passed", "tests", "signals", "conflicts", "calls", "tokens", "inputs", "cached",
            "early", "present", "persistent", "cleared", "emerged", "last_tokens",
            "ref_a", "ref_b", "ref_self")},
            early_tasks=sum(int(r["early"]) > 0 for r in tasks.values()),
            early_false=sum(int(r["early"]) > 0 and int(data["draft"][k]["solved"]) for k, r in tasks.items()),
            inbox=total("inbox"),
            inbox_false=sum(int(tasks[k]["inbox"]) and solved(k) for k in tasks),
            inbox_missed=(None if key in ("spec", "draft", "solo") else
                          sum(not int(tasks[k]["inbox"]) and not solved(k) for k in tasks)),
            inbox_conflict=sum(int(r["inbox"]) * int(r["prior_conflict"]) for r in tasks.values()),
            triggered=sum(positive(k) for k in tasks),
            false_alarms=sum(positive(k) and solved(k) for k in tasks),
            misses=(None if key in ("spec", "draft") else sum(not positive(k) and not solved(k) for k in tasks)),
            seconds=round(sum(float(r["seconds"]) for r in tasks.values()), 3),
            by_panel={p: sum(int(r["solved"]) for r in tasks.values() if r["panel"] == p)
                      for p in ("old", "extra")})
    pairs = {}
    for k, other in data.items():
        if k == "TXP":
            continue
        full = data["TXP"]
        delta = {i: int(full[i]["solved"]) - int(other[i]["solved"]) for i in full}
        pairs[k] = dict(wins=[i for i in full if delta[i] > 0], losses=[i for i in full if delta[i] < 0],
                        changed_requests=sum(full[i]["request"] != other[i]["request"] for i in full),
                        changed_code=sum(full[i]["version"] != other[i]["version"] for i in full))
    return dict(arms=report, full_vs=pairs)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--metrics", type=Path)
    source.add_argument("--runs", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.metrics:
        with args.metrics.open(encoding="utf8", newline="") as f:
            records = list(csv.DictReader(f))
    else:
        records = list(collect(args.runs, args.archive))
        with (args.out / "cases.csv").open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    (args.out / "summary.json").write_text(json.dumps(summarize(records), indent=2) + "\n", encoding="utf8")
