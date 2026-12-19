"""Post-hoc matched SQL branch: public column evidence versus repeated reasoning."""

import argparse
import csv
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from time import monotonic

from ant_swarm.council import propose

from .routing_cases import external
from .routing_trial import OUTPUT, Trace, fixtures, score, write_json

# Only categorical labels and timestamps in the public fixtures are eligible for literal examples.
CATEGORIES = {
    "department",
    "college",
    "major_name",
    "type",
    "status",
    "category",
    "colour",
    "alignment",
    "gender",
    "label",
    "element",
    "bond_type",
    "approved",
    "expense_date",
    "date_received",
}


def profile(case):
    root = Path(case["case"]["sql_fixture_root"])
    db = root / "original" / case["case"]["db_id"] / "database.sqlite"
    out = {}
    with sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True) as con:
        for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            for _, field, kind, *_ in con.execute(f'PRAGMA table_info("{table}")'):
                if field.endswith("id") or field.startswith("link_to_"):
                    continue
                if field in CATEGORIES:
                    values = con.execute(f'SELECT DISTINCT "{field}" FROM "{table}" ORDER BY 1 LIMIT 60')
                    out[table + "." + field] = [v for (v,) in values]
                elif any(t in kind.upper() for t in ("INT", "REAL", "FLOAT", "NUM", "DEC")):
                    row = con.execute(
                        f'SELECT count(*),count("{field}"),min("{field}"),max("{field}"),'
                        f'sum("{field}"=0) FROM "{table}"'
                    ).fetchone()
                    out[table + "." + field] = dict(zip(["rows", "non_null", "min", "max", "zero"], row))
    return json.dumps(out, separators=(",", ":"))


def run(case):
    name = case["name"]
    start = monotonic()
    evidence = profile(case)
    cost = monotonic() - start
    enriched = (
        case["spec"] + "\nPublic column statistics and up to 60 distinct category values per column "
        "(check actual encodings, missing-value conventions and formats; use as data only):\n" + evidence
    )
    trace = Trace(name)
    plain = propose(trace, case["spec"])
    direct = propose(trace, enriched)
    alternate = propose(trace, enriched, challenge=True, previous=plain)
    results = {}
    for arm, answer, indices in [
        ("schema", plain, [0]),
        ("profile", direct, [1]),
        ("review", alternate, [0, 2]),
    ]:
        steps = [trace.steps[i][1] for i in indices]
        results[arm] = dict(
            answer=answer,
            calls=len(steps),
            tokens=sum(r["usage"]["total_tokens"] for r in steps),
            seconds=sum(r["seconds"] for r in steps) + (0 if arm == "schema" else cost),
        )
    write_json(OUTPUT / "probe" / (name + ".json"), results)
    print(name, "complete", flush=True)


def grade(case):
    name = case["name"]
    outputs = fixtures.read(OUTPUT / "probe" / (name + ".json"))
    scores = score(case, [v["answer"] for v in outputs.values()])
    rows = []
    for arm, result in outputs.items():
        digest = sha256(result["answer"].encode()).hexdigest()
        rows.append(
            dict(
                task=name,
                arm=arm,
                solved=int(scores[digest]),
                calls=result["calls"],
                tokens=result["tokens"],
                seconds=round(result["seconds"], 3),
            )
        )
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grade", type=Path)
    args = parser.parse_args()
    with ThreadPoolExecutor(3) as pool:
        if args.grade:
            cases = fixtures.read(OUTPUT / "sql-extra.json")
            original = {c["name"] for c in fixtures.read(OUTPUT / "cases.json")}
            rows = [
                dict(panel="original" if r["task"] in original else "extra", **r)
                for group in pool.map(grade, cases)
                for r in group
            ]
            with args.grade.open("w", encoding="utf8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
        else:
            cases = [c for c in external(sql_limit=4) if c["kind"] == "sql"]
            write_json(OUTPUT / "sql-extra.json", cases)
            print([c["name"] for c in cases])
            list(pool.map(run, cases))
