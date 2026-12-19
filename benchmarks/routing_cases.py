"""Prepare offline contracts and reference-check the two external benchmark slices."""

import ast
import json
import random
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import permutations

from . import coordination_fixtures as fixtures
from . import expanded_sql, expanded_suite
from .usable_agents import OUTPUT, write_json

CODES = [89, 92, 161, 227, 287, 308, 341, 800, 879, 915, 942, 969, 1022, 1053, 1057]


def external(*, sql_limit=2):
    base = list(fixtures.development().values())
    data = expanded_suite.INPUTS / "static"
    rows = {
        r["row"]["task_id"]: r
        for i in (0, 100)
        for r in fixtures.read(data / f"bigcodebench-rows-{i}.json")["rows"]
    }
    template = next(c for c in base if c["benchmark"] == "bigcodebench-hard")
    private = OUTPUT / "private"
    choices = [rows[f"BigCodeBench/{i}"] for i in CODES]
    write_json(private / "bigcodebench-hidden.json", {str(r["row_idx"]): r["row"] for r in choices})

    def verify(r):
        row = r["row"]
        task = row["complete_prompt"]
        func = ast.parse(task).body[-1]
        assert isinstance(func, ast.FunctionDef) and len(func.body) == 1 and ast.get_docstring(func)
        name = row["task_id"].replace("BigCodeBench/", "code-")
        visible = OUTPUT / "public" / name
        visible.mkdir(exist_ok=True, parents=True)
        (visible / "TASK.txt").write_text(task, encoding="utf8")
        case = dict(
            template,
            task_id=row["task_id"],
            row_index=r["row_idx"],
            instruction=task,
            private_dir=str(private),
            visible_dir=str(visible),
        )
        ok = fixtures.reference(name, case)
        print("reference", name, ok, flush=True)
        if ok:
            return dict(
                name=name,
                kind="code",
                spec=task + "\nReturn complete Python source for solution.py "
                "including all imports and task_func. No markdown.",
                case=case,
            )

    with ThreadPoolExecutor(3) as pool:
        good = []
        for i in range(0, len(choices), 3):
            good += [v for v in pool.map(verify, choices[i : i + 3]) if v]
            if len(good) >= 6:
                break
        assert len(good) >= 6
        yield from good[:6]
    sql = expanded_suite.INPUTS / "sql"
    raw = (sql / "mini_dev_sqlite.jsonl").read_bytes()
    assert sha256(raw).hexdigest() == expanded_sql.DATA_SHA
    used = {c["task_id"] for c in base + list(fixtures.holdout().values()) if c.get("db_id")}
    for db in sorted(expanded_sql.ASSETS):
        template = next(c for c in base if c.get("db_id") == db)
        path = sql / "original" / db / "database.sqlite"
        with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as con:
            schema = "\n".join(
                r[0] for r in con.execute("SELECT sql FROM sqlite_master WHERE type='table' ORDER BY name")
            )
        n = 0
        for row in sorted(map(json.loads, raw.splitlines()), key=lambda r: -r["question_id"]):
            q = row["question_id"]
            if q in used or row["db_id"] != db or row["difficulty"] != "challenging":
                continue
            if not expanded_sql._read_query(path, row["SQL"])["row_count"]:
                continue
            name = f"sql-{q}"
            spec = row["question"] + "\nEvidence: " + (row["evidence"] or "") + "\n" + schema
            visible = OUTPUT / "public" / name
            visible.mkdir(exist_ok=True, parents=True)
            (visible / "schema.txt").write_text(schema, encoding="utf8")
            case = dict(template, instruction=spec, task_id=q, visible_dir=str(visible))
            assert fixtures.reference(name, case)
            yield dict(
                name=name, kind="sql", case=case, spec=spec + "\nReturn one SQLite SELECT or WITH query only."
            )
            n += 1
            if n == sql_limit:
                break
        assert n == sql_limit


def generated(i):
    rng = random.Random(87001 + i)
    size = 6 + i // 2
    tasks = [[chr(65 + j), rng.randint(1, 6), rng.randint(4, 23), rng.randint(1, 8)] for j in range(size)]
    deps = [["A", "D"], ["B", "E"], ["D", "F"]]

    def cost(order):
        times = total = 0
        for _, duration, due, weight in order:
            times += duration
            total += weight * max(0, times - due)
        return total

    valid = (
        p
        for p in permutations(tasks)
        if all(p.index(tasks[ord(a) - 65]) < p.index(tasks[ord(b) - 65]) for a, b in deps)
    )
    optimum = min(map(cost, valid))
    yield dict(
        name=f"schedule-{i}",
        kind="schedule",
        jobs=tasks,
        deps=deps,
        expected=optimum,
        spec="One machine, start at time 0, no idle or preemption. Each job [ID,duration,due,weight] "
        "must run once. Minimize sum of weight * max(0,finish-due). Any optimal order accepted. "
        "Precedence A before D, B before E, D before F. Answer only the string of letters, no spaces.\n"
        + json.dumps(tasks),
    )
    accounts = {f"C{j}": "ABCD"[j % 4] for j in range(12)}
    rates = dict(X=3, Y=5, Z=7)
    rows = [
        [j, rng.choice(list(accounts)), rng.choice(list(rates)), rng.randint(1, 89), rng.choice([1, 1, -1])]
        for j in range(24 + 4 * i)
    ]
    for _ in range(8):
        key = rng.randrange(len(rows) // 2)
        rows.append([key, rng.choice(list(accounts)), rng.choice(list(rates)), rng.randint(1, 45), 1])
    balances = dict.fromkeys("ABCD", 0)
    for _, customer, currency, amount, sign in {r[0]: r for r in rows}.values():
        balances[accounts[customer]] += rates[currency] * amount * sign
    yield dict(
        name=f"ledger-{i}",
        kind="ledger",
        expected=balances,
        spec="Reconcile transactions. Only the LAST row per transaction ID survives. Join customer to "
        "region. Sum amount * sign * exchange rate by region. Output just JSON with keys A,B,C,D and "
        "integer values. Rows: [transaction ID,customer,currency,amount,sign].\n"
        + json.dumps(dict(customers=accounts, rates=rates, rows=rows), separators=(",", ":")),
    )


if __name__ == "__main__":
    cases = list(external()) + [c for i in range(6) for c in generated(i)]
    assert len(cases) == 24
    write_json(OUTPUT / "cases.json", cases)
    print([c["name"] for c in cases])
