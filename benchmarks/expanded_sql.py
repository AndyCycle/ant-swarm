"""Pinned BIRD Mini-Dev challenging SQLite fixtures and original EX scorer."""

import json
import re
import shutil
import sqlite3
import tarfile
import time
from hashlib import sha256
from pathlib import Path
from urllib.request import Request, urlopen

from .usable_agents import docker, execute, write_json

REPO_REV = "1c49a375e76c471e218564da3f4617513d33e371"
DATA_REV = "5b256b5a9c17478f06ed6912612e9a14d17065c8"
DATA_SHA = "926af2a0d1b47e5d0d15a7aa8a34d4721007f4550a881555b6a89496b54a2606"
EVALUATOR_SHA = {
    "evaluation_ex.py": "da1bbcd4530be83692d7c650c814ea9704bb710d0c953eb75d02ccb38233cf89",
    "evaluation_utils.py": "f6943d249caac5aeaef9bce21d43dbf29dcef85a0c965a76df032a9542f308bf",
}
REGISTRY_REPO = "3036197201/bird-mini-dev-sqlite"
# Three smallest official 2026 amd64 DB images, then two lowest challenging IDs
# per DB. Image sizes and digests were fixed before candidate episodes.
ASSETS = {
    "superhero": {
        "manifest": "c96a0c7f7d3e7d2454b42bba4537da182395b916c121a55e4f2d0d84999dfec8",
        "image_compressed_bytes": 841344057,
        "layer": "f08a59d7fa72ee0f719adc00fc1cc3cb6c721699b29146b05a00472c9e516488",
        "layer_bytes": 105379,
    },
    "student_club": {
        "manifest": "f874e1caf9daa5eea6c21b24a0600e547f3fd2e0fec9402d853ac6cc73f3b840",
        "image_compressed_bytes": 841857003,
        "layer": "0a3b5bbc328122c9a8df23b0aa60ee262d6bc23a1ac10d787ff5484f267f172d",
        "layer_bytes": 618325,
    },
    "toxicology": {
        "manifest": "c3b8424eac6214f50f7e5ac649549ce461e4936483d0bbf610d488916d16818e",
        "image_compressed_bytes": 841892012,
        "layer": "4e7958410b66a21959c5e5ec13abf303bc2693a769c30d94cff6064a28b59ca3",
        "layer_bytes": 653334,
    },
}
SELECTION_RULE = (
    "Select the three official 2026 amd64 database images with smallest compressed "
    "size (tie: db_id), then the two lowest question_id records per database with "
    "difficulty=challenging and SELECT/WITH-only gold SQL. Exclude only fixtures "
    "whose gold SQL errors, exceeds 30 seconds or returns no rows; record exclusions "
    "and advance to the next ascending ID. No candidate output is consulted."
)


def _download(path, url, digest=None, headers=None):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(urlopen(Request(url, headers=headers or {}), timeout=120).read())
    if digest is not None and sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Source hash mismatch: {path}")


def _read_query(db, query):
    """Boundary check/metadata only; upstream execute_sql determines EX."""
    if not re.match(r"^\s*(SELECT|WITH)\b", query, flags=re.I):
        raise ValueError("Output must be one SELECT or WITH query")
    started = time.monotonic()
    with sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.set_progress_handler(lambda: int(time.monotonic() - started > 30), 10000)
        cursor = connection.execute(query)
        rows = cursor.fetchall()
        return {"row_count": len(rows), "column_count": len(cursor.description),
                "result_sha256": sha256(json.dumps(rows, ensure_ascii=False, default=str).encode()).hexdigest(),
                "seconds": round(time.monotonic() - started, 6)}


def prepare(inputs: Path, image: str) -> dict:
    root = inputs / "sql"
    root.mkdir(parents=True, exist_ok=True)
    hf = f"https://huggingface.co/datasets/birdsql/bird_mini_dev/resolve/{DATA_REV}/"
    _download(root / "mini_dev_sqlite.jsonl", hf + "data/mini_dev_sqlite.jsonl", DATA_SHA)
    _download(root / "manifest.json", hf + "data/manifest.json")
    upstream = root / "upstream"
    for filename, digest in EVALUATOR_SHA.items():
        _download(upstream / filename,
                  f"https://raw.githubusercontent.com/bird-bench/mini_dev/{REPO_REV}/evaluation/{filename}", digest)
    rows = [json.loads(line) for line in (root / "mini_dev_sqlite.jsonl").read_text(encoding="utf-8").splitlines()]
    selection = {"rule": SELECTION_RULE, "declared_before_candidate_runs": True,
                 "repository_revision": REPO_REV, "data_revision": DATA_REV,
                 "data_sha256": DATA_SHA, "assets": ASSETS, "excluded": [], "selected": []}
    # Save the rule before even running fixture reference queries.
    write_json(root / "selection-rule.json", {k: v for k, v in selection.items() if k not in ("selected", "excluded")})
    token = None
    catalog = {}
    for db_id, asset in ASSETS.items():
        archive = root / (db_id + ".tar.gz")
        if not archive.exists():
            if token is None:
                token = json.load(urlopen("https://auth.docker.io/token?service=registry.docker.io&scope=repository:"
                                          + REGISTRY_REPO + ":pull", timeout=60))["token"]
            _download(archive, f"https://registry-1.docker.io/v2/{REGISTRY_REPO}/blobs/sha256:{asset['layer']}",
                      asset["layer"], {"Authorization": "Bearer " + token})
        if sha256(archive.read_bytes()).hexdigest() != asset["layer"]:
            raise ValueError(f"Database layer hash mismatch: {archive}")
        original = root / "original" / db_id
        original.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                if member.isfile() and member.name.endswith(".sqlite"):
                    (original / "database.sqlite").write_bytes(bundle.extractfile(member).read())
                elif member.isfile() and "/database_description/" in member.name:
                    dest = original / "database_description" / Path(member.name).name
                    dest.parent.mkdir(exist_ok=True)
                    dest.write_bytes(bundle.extractfile(member).read())
        db = original / "database.sqlite"
        db_hash = sha256(db.read_bytes()).hexdigest()
        count = 0
        for row in sorted((r for r in rows if r["db_id"] == db_id and r["difficulty"] == "challenging"),
                          key=lambda r: r["question_id"]):
            try:
                metadata = _read_query(db, row["SQL"])
                if metadata["row_count"] == 0:
                    raise ValueError("Reference query returned no rows")
            except (ValueError, sqlite3.Error) as error:
                selection["excluded"].append({"question_id": row["question_id"], "db_id": db_id,
                                              "error": f"{type(error).__name__}: {error}"})
                continue
            name = f"bird-{row['question_id']}"
            visible = root / "visible" / name
            visible.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(db, visible / "database.sqlite")
            if (original / "database_description").exists():
                shutil.copytree(original / "database_description", visible / "database_description", dirs_exist_ok=True)
            with sqlite3.connect(db) as connection:
                schema = "\n\n".join(sql for (sql,) in connection.execute(
                    "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"))
            (visible / "schema.txt").write_text(schema + "\n", encoding="utf-8")
            public = {key: value for key, value in row.items() if key != "SQL"}
            write_json(visible / "question.json", public)
            instruction = (row["question"] + "\n\nEvidence: " + (row["evidence"] or "(none supplied)") +
                           "\n\nThe original SQLite database is database.sqlite in the current directory; "
                           "schema.txt and any supplied database_description files describe it. "
                           "You may inspect the database using Python sqlite3. Write a complete solution.py "
                           "that prints exactly one SQLite SELECT query, optionally using WITH, to standard output. "
                           "Print the query itself, without Markdown, explanatory text, or query results. "
                           "The evaluator runs python solution.py and scores that query against the original database. "
                           "Preserve the supplied database and input files.")
            catalog[name] = {"benchmark": "bird-sql-mini-dev", "task_id": row["question_id"],
                             "revision": DATA_REV, "image": image, "visible_dir": str(visible),
                             "read_files": ["schema.txt"], "instruction": instruction,
                             "sql_fixture_root": str(root), "db_id": db_id, "difficulty": "challenging"}
            selection["selected"].append({"question_id": row["question_id"], "db_id": db_id,
                                           "database_sha256": db_hash, "database_bytes": db.stat().st_size,
                                           "question_sha256": sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                                           "gold_execution": metadata})
            count += 1
            if count == 2:
                break
        if count != 2:
            raise RuntimeError(f"Unable to select two valid challenging questions for {db_id}")
    selection["evaluator_sha256"] = EVALUATOR_SHA
    write_json(root / "selection.json", selection)
    write_json(root / "cases.json", catalog)
    return catalog


# This driver imports the two original, unmodified upstream files. Metadata and
# errors are diagnostic; EX is returned by original execute_model/execute_sql.
SCORER = r'''
import json, pathlib, re, sqlite3, sys, time
sys.path.insert(0, '/tmp/bird-private/upstream')
from evaluation_ex import execute_model
root = pathlib.Path('/tmp/bird-private')
record = json.loads((root / 'record.json').read_text())
pred = record['predicted_sql']
started = time.monotonic()
diagnostics = {}
if not re.match(r'^\s*(SELECT|WITH)\b', pred, re.I):
    diagnostics['error'] = 'Output must be one SELECT or WITH query'
    diagnostics['contract_error'] = True
    score = None
else:
    try:
        conn = sqlite3.connect('file:/tmp/bird-private/database.sqlite?mode=ro', uri=True)
        conn.execute('PRAGMA query_only=ON')
        conn.set_progress_handler(lambda: int(time.monotonic()-started > 30), 10000)
        cur = conn.execute(pred)
        rows = cur.fetchall()
        diagnostics.update(row_count=len(rows), column_count=len(cur.description))
        conn.close()
    except Exception as error:
        diagnostics['error'] = type(error).__name__ + ': ' + str(error)
        if 'readonly' in str(error).lower():
            diagnostics['contract_error'] = True
    # Read-only preflight rejects write statements, preventing the candidate from
    # changing the database before upstream executes the reference query.
    if diagnostics.get('contract_error'):
        score = None
    else:
        score = execute_model(pred, record['SQL'], str(root/'database.sqlite'), record['question_id'], 30.0, 'SQLite')
result = {'original_score': score, 'diagnostics': diagnostics, 'seconds': round(time.monotonic()-started,6)}
(root/'score.json').write_text(json.dumps(result))
print(json.dumps(result))
'''


def grade(case: dict, directory: Path, container: str, oracle: bool = False) -> dict:
    root = Path(case["sql_fixture_root"])
    rows = [json.loads(line) for line in (root / "mini_dev_sqlite.jsonl").read_text(encoding="utf-8").splitlines()]
    row = next(row for row in rows if row["question_id"] == case["task_id"])
    judge = directory / "sql-verifier"
    judge.mkdir(parents=True, exist_ok=True)
    if oracle:
        execution = {"exit": 0, "output": row["SQL"], "oracle": "gold SQL passed directly to original EX scorer"}
    else:
        run = docker("exec", "-w", "/app", container, "timeout", "--kill-after=3", "60", "python", "solution.py",
                     timeout=80, check=False)
        execution = {"exit": run.returncode, "output": run.stdout.decode("utf-8", "replace"),
                     "stderr": run.stderr.decode("utf-8", "replace")}
    write_json(judge / "candidate-execution.json", execution)
    predicted = execution["output"].strip()
    (judge / "predicted.sql").write_text(predicted + "\n", encoding="utf-8")
    private = judge / "private"
    private.mkdir(exist_ok=True)
    shutil.copytree(root / "upstream", private / "upstream", dirs_exist_ok=True)
    shutil.copyfile(root / "original" / case["db_id"] / "database.sqlite", private / "database.sqlite")
    write_json(private / "record.json", {"question_id": row["question_id"], "SQL": row["SQL"],
                                        "predicted_sql": predicted})
    (private / "score.py").write_text(SCORER, encoding="utf-8")
    docker("cp", str(private) + "/.", f"{container}:/tmp/bird-private")
    result = execute(container, "python -I /tmp/bird-private/score.py", timeout=70)
    write_json(judge / "scorer-execution.json", result)
    if result["exit"] != 0:
        raise RuntimeError(f"BIRD scorer failed for task {case['task_id']}: {result['output']}")
    docker("cp", f"{container}:/tmp/bird-private/score.json", judge / "original-score.json")
    scored = json.loads((judge / "original-score.json").read_text(encoding="utf-8"))
    reward = int(execution["exit"] == 0 and scored["original_score"] is not None
                 and scored["original_score"]["res"] == 1)
    report = {"benchmark": case["benchmark"], "task_id": case["task_id"], "reward": reward,
              "resolved": bool(reward), "tests": {"tests": 1, "passed": reward, "failed": 1 - reward},
              "metric": "EX", "db_id": case["db_id"], "difficulty": "challenging",
              "program_exit": execution["exit"], "original_score": scored["original_score"],
              "diagnostics": scored["diagnostics"], "repository_revision": REPO_REV,
              "data_revision": DATA_REV}
    write_json(directory / "grade.json", report)
    if oracle and reward != 1:
        raise RuntimeError(f"BIRD oracle verification failed: {report}")
    return report
