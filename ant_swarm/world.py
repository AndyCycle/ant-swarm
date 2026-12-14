import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class Signal:
    """Receive contents for reads, but only check versions for watches."""
    target: str
    evidence: str
    reads: tuple[str, ...] = ()
    watches: tuple[str, ...] = ()


@dataclass(frozen=True)
class Task:
    artifacts: dict[str, dict]
    editable: tuple[str, ...]
    check: Callable[[dict[str, dict]], list[Signal]]
    migration: dict[str, dict] | None = None


@dataclass(frozen=True)
class Job:
    worker: int
    target: str
    evidence: str
    contents: dict[str, dict]
    versions: dict[str, int]


class World:
    def __init__(self, db: sqlite3.Connection, task: Task):
        self.db = db
        self.task = task
        db.executescript("""
            CREATE TABLE artifacts (name TEXT PRIMARY KEY, version INTEGER, content TEXT);
            CREATE TABLE signals (target TEXT PRIMARY KEY, evidence TEXT, reads TEXT, watches TEXT);
            CREATE TABLE claims (target TEXT PRIMARY KEY, worker INTEGER);
            CREATE TABLE events (seq INTEGER PRIMARY KEY, utc TEXT, event TEXT, details TEXT);
        """)
        with db:
            db.executemany(
                "INSERT INTO artifacts VALUES (?, 1, ?)",
                [(name, json.dumps(content)) for name, content in task.artifacts.items()],
            )
            self._refresh_signals()

    def _event(self, event: str, **details) -> None:
        self.db.execute(
            "INSERT INTO events (utc, event, details) VALUES (?, ?, ?)",
            (datetime.now(UTC).isoformat(timespec="milliseconds"), event, json.dumps(details)),
        )

    def record(self, event: str, **details) -> None:
        with self.db:
            self._event(event, **details)

    def _refresh_signals(self) -> None:
        contents = {
            name: json.loads(content)
            for name, content in self.db.execute("SELECT name, content FROM artifacts")
        }
        signals = self.task.check(contents)
        self.db.execute("DELETE FROM signals")
        self.db.executemany(
            "INSERT INTO signals VALUES (?, ?, ?, ?)",
            [(s.target, s.evidence, json.dumps(s.reads), json.dumps(s.watches)) for s in signals],
        )
        self._event("checked", signals={signal.target: signal.evidence for signal in signals})

    def pending(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT target, evidence FROM signals ORDER BY target"))

    def ready_targets(self, *, demand_slots: int | None = None) -> frozenset[str]:
        """Defer a repair while any of its editable inputs also needs repair."""
        dependencies = {target: (set(json.loads(inputs)) | set(json.loads(watches))) - {target}
                        for target, inputs, watches in self.db.execute("SELECT target, reads, watches FROM signals")
                        if target in self.task.editable}
        ready = frozenset(t for t, deps in dependencies.items() if deps.isdisjoint(dependencies))
        if demand_slots is not None and len(ready) > demand_slots:
            # Each open target contributes one vote per relevant upstream target.
            votes = Counter(dep for deps in dependencies.values() for dep in deps if dep in ready)
            selected = sorted(ready, key=lambda t: (-votes[t], t))[:demand_slots]
            self.record("demand", waiting={t: votes[t] for t in sorted(ready)}, selected=selected)
            return frozenset(selected)
        if ready or not dependencies:
            return ready
        # Every pending target is blocked. Follow dependencies into a cycle and
        # permit one member to write, then check the new state before proceeding.
        target = min(dependencies)
        seen = set()
        while target not in seen:
            seen.add(target)
            target = min(dependencies[target] & dependencies.keys())
        return frozenset([target])

    def claim(self, worker: int, eligible: frozenset[str], round_number: int) -> Job | None:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            candidates = self.db.execute("""
                SELECT signals.target, evidence, reads, watches FROM signals
                LEFT JOIN claims USING (target) WHERE claims.target IS NULL
                ORDER BY signals.target
            """)
            candidate = next((row for row in candidates if row[0] in eligible), None)
            candidates.close()
            if candidate is None:
                return None
            target, evidence, reads, watches = candidate
            contents = {}
            versions = {}
            for name in dict.fromkeys([target, *json.loads(reads)]):
                version, content = self.db.execute(
                    "SELECT version, content FROM artifacts WHERE name = ?", (name,),
                ).fetchone()
                versions[name] = version
                contents[name] = json.loads(content)
            for name in json.loads(watches):
                if name not in versions:
                    versions[name] = self._version(name)
            self.db.execute("INSERT INTO claims VALUES (?, ?)", (target, worker))
            self._event("claimed", round=round_number, worker=worker, target=target,
                        versions=versions, evidence=evidence)
            return Job(worker, target, evidence, contents, versions)

    def _version(self, name: str) -> int:
        return self.db.execute("SELECT version FROM artifacts WHERE name = ?", (name,)).fetchone()[0]

    def _write(self, name: str, content: dict) -> None:
        self.db.execute("UPDATE artifacts SET version = version + 1, content = ? WHERE name = ?",
                        (json.dumps(content), name))

    def migrate(self, changes: dict[str, dict], round_number: int) -> None:
        with self.db:
            for name, content in changes.items():
                self._write(name, content)
            self._event("world_changed", round=round_number,
                        versions={name: self._version(name) for name in changes})
            self._refresh_signals()

    def finish(self, job: Job, round_number: int, content: dict | None,
               error: str | None) -> str:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            details = dict(round=round_number, worker=job.worker, target=job.target)
            current = {name: self._version(name) for name in job.versions}
            if error is not None:
                outcome = "action_rejected"
                details["reason"] = error
            elif current != job.versions:
                outcome = "stale"
                details.update(expected=job.versions, actual=current)
            elif content == job.contents[job.target]:
                outcome = "action_rejected"
                details["reason"] = "no_change"
            else:
                outcome = "committed"
                self._write(job.target, content)
                details["version"] = self._version(job.target)
            self.db.execute("DELETE FROM claims WHERE target = ?", (job.target,))
            self._event(outcome, **details)
            if outcome == "committed":
                self._refresh_signals()
            return outcome


def read_events(path: Path, event: str | None = None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        query = "SELECT seq, utc, event, details FROM events"
        if event is None:
            rows = db.execute(query + " ORDER BY seq")
        else:
            rows = db.execute(query + " WHERE event = ? ORDER BY seq", (event,))
        for seq, utc, kind, details in rows:
            yield dict(seq=seq, utc=utc, event=kind, **json.loads(details))
