import json
import sqlite3
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from time import perf_counter

from .models import Model, ModelError, Reply
from .world import Job, Task, World


def _messages(job: Job) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": (
            'Repair the target artifact using the check evidence and supplied snapshot. '
            'Return only a JSON object of the form {"content": { ... }} with the complete '
            'replacement object for the target. Keep unrelated content. No Markdown fences.'
        )},
        {"role": "user", "content": json.dumps({
            "target": job.target, "evidence": job.evidence, "artifacts": job.contents,
        }, ensure_ascii=False)},
    ]


def _action(reply: Reply) -> tuple[dict | None, str | None]:
    if reply.finish_reason == "length":
        return None, "output_truncated"
    try:
        action = json.loads(reply.text)
    except json.JSONDecodeError:
        return None, "invalid_json"
    if not isinstance(action, dict) or set(action) != {"content"} or not isinstance(action["content"], dict):
        return None, "invalid_action"
    return action["content"], None


def run(task: Task, model: Model, output_dir: Path, *, strategy: str = "signals",
        workers: int = 3, max_calls: int = 12) -> dict:
    """Run a task into a new directory and return its summary."""
    if strategy not in {"fixed", "signals", "ready", "demand"}:
        raise ValueError("strategy must be fixed, signals, ready or demand")
    if workers < 1 or max_calls < 1:
        raise ValueError("workers and max_calls must be positive")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True)
    eligibility = [
        frozenset(task.editable[index::workers] if strategy == "fixed" else task.editable)
        for index in range(workers)
    ]
    outcomes = Counter()
    usage = Counter()
    written = set()
    input_bytes = 0
    calls_with_usage = calls = round_number = recovery_width = 0
    change_time = None
    change_round = None
    status = "passed"
    started = perf_counter()

    with closing(sqlite3.connect(output_dir / "world.sqlite3")) as db, ThreadPoolExecutor(workers) as pool:
        world = World(db, task)
        world.record("run_started", strategy=strategy, workers=workers, max_calls=max_calls,
                     eligible={str(index): sorted(targets) for index, targets in enumerate(eligibility, 1)})
        while world.pending() or (task.migration and change_time is None):
            if calls == max_calls:
                status = "call_budget_exhausted"
                break

            round_number += 1
            jobs = []
            if strategy in ("ready", "demand"):
                slots = min(workers, max_calls - calls) if strategy == "demand" else None
                targets = world.ready_targets(demand_slots=slots)
                world.record("ready", round=round_number, targets=sorted(targets))
                eligibility = [targets] * workers
            for worker, eligible in enumerate(eligibility, 1):
                job = world.claim(worker, eligible, round_number)
                if job is not None:
                    jobs.append(job)
                if calls + len(jobs) == max_calls:
                    break

            if change_time is not None:
                recovery_width = max(recovery_width, len(jobs))
            attempts = []
            for job in jobs:
                messages = _messages(job)
                size = sum(len(m["content"].encode("utf-8")) for m in messages)
                input_bytes += size
                world.record("model_requested", round=round_number, worker=job.worker, target=job.target,
                             input_bytes=size)
                attempts.append((job, pool.submit(model.generate, messages)))
                calls += 1

            if task.migration and change_time is None:
                # Inject after the initial snapshot reads and before any actions commit.
                world.migrate(task.migration, round_number)
                change_time = perf_counter()
                change_round = round_number
            elif not attempts:
                status = "no_eligible_work"
                break

            for job, future in attempts:
                details = dict(round=round_number, worker=job.worker, target=job.target)
                try:
                    reply = future.result()
                except ModelError as exc:
                    outcomes["model_error"] += 1
                    world.record("model_error", **details, reason=str(exc))
                    content, error = None, "model_error"
                else:
                    world.record("model_replied", **details, model=reply.model, usage=reply.usage,
                                 finish_reason=reply.finish_reason)
                    if reply.usage:
                        calls_with_usage += 1
                        usage.update(reply.usage)
                    content, error = _action(reply)
                outcome = world.finish(job, round_number, content, error)
                outcomes[outcome] += 1
                if outcome == "committed":
                    written.add(job.target)

            world.record("round_finished", round=round_number, claimed=len(jobs), pending=world.pending())
            if outcomes["model_error"] and world.pending():
                status = "model_error"
                break

        ended = perf_counter()
        summary = {
            "strategy": strategy,
            "status": status,
            "workers": workers,
            "calls": calls,
            "input_bytes": input_bytes,
            "commits": outcomes["committed"],
            "rewrites": outcomes["committed"] - len(written),
            "stale": outcomes["stale"],
            "rejected": outcomes["action_rejected"],
            "model_errors": outcomes["model_error"],
            "rounds": round_number,
            "recovery_rounds": round_number - change_round if change_round is not None else None,
            "recovery_width": recovery_width if change_round is not None else None,
            "elapsed_seconds": round(ended - started, 4),
            "recovery_seconds": round(ended - change_time, 4) if change_time is not None else None,
            "calls_with_usage": calls_with_usage,
            "usage": dict(usage),
            "pending": world.pending(),
        }
        world.record("run_finished", **summary)

    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
