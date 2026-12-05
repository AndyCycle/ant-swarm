"""One fresh native Codex/DeepSeek attempt per frozen Dec2 core case."""

import hashlib
import json
from datetime import UTC, datetime
from time import perf_counter

from . import codex_deepseek, further_suite
from .usable_agents import OUTPUT, ROOT, write_json


def main():
    names = sorted(n for n in further_suite.cases() if not n.startswith("legacy-"))
    assert len(names) == 36
    frozen = OUTPUT / "codex36-protocol.json"
    files = ["benchmarks/codex_deepseek.py", "benchmarks/codex_mcp_terminal.py",
             "benchmarks/run_codex_dec05.py", "benchmarks/dec05_gateway.py",
             "runs/bench-inputs/codex-deepseek-eval/models.benchmark.json",
             "runs/bench-inputs/further-eval/cases.json"]
    protocol = {"frozen_at_utc": datetime.now(UTC).isoformat(), "cases": names,
                "arm": codex_deepseek.ARM, "model": "deepseek-flash", "reasoning": "none",
                "requests_per_task": 36, "output_tokens_per_request": 3072,
                "maximum_simultaneous_contexts": 3, "case_execution": "sequential",
                "source_sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in files}}
    if frozen.exists():
        old = json.loads(frozen.read_text())
        assert old["source_sha256"] == protocol["source_sha256"]
    else:
        write_json(frozen, protocol)
    for index, name in enumerate(names, 1):
        directory = OUTPUT / codex_deepseek.ARM / name
        if (directory / "grade.json").exists():
            continue
        if directory.exists():
            raise FileExistsError("Partial candidate requires explicit inspection: " + str(directory))
        write_json(OUTPUT / "codex36-progress.json", {"case": name, "index": index, "total": 36,
                   "started_at_utc": datetime.now(UTC).isoformat()})
        print("START", index, name, flush=True)
        started = perf_counter()
        codex_deepseek.run(name, suite=further_suite)
        grade = further_suite.grade(codex_deepseek.ARM, name)
        print("SCORED", name, grade["reward"], round(perf_counter() - started, 3), flush=True)
    write_json(OUTPUT / "codex36-progress.json", {"phase": "complete", "completed_at_utc": datetime.now(UTC).isoformat()})


if __name__ == "__main__":
    main()
