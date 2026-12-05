"""Same-task collaboration through a versioned evidence board and public checks."""

import json
import sqlite3
from pathlib import Path
from time import perf_counter

from .models import ModelError


TOOLS = [
    {"type": "function", "function": {"name": "terminal", "description": "Act in the shared task environment. Its result becomes shared evidence.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "publish_evidence", "description": "Publish a finding or hypothesis and yield this work segment. Cite observed evidence IDs; unsupported claims remain hypotheses.",
     "parameters": {"type": "object", "properties": {"summary": {"type": "string"}, "evidence_ids": {"type": "array", "items": {"type": "integer"}}}, "required": ["summary", "evidence_ids"]}}},
    {"type": "function", "function": {"name": "get_evidence", "description": "Read complete earlier observations from the shared board.",
     "parameters": {"type": "object", "properties": {"ids": {"type": "array", "items": {"type": "integer"}}}, "required": ["ids"]}}},
    {"type": "function", "function": {"name": "add_check", "description": "Register a public reproduction or contract check. Exit zero must indicate that this check passes. It is rerun at handoff and finish.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "command": {"type": "string"}}, "required": ["name", "command"]}}},
    {"type": "function", "function": {"name": "finish", "description": "Deliver the current candidate. Public failures block delivery while budget remains; hidden correctness is evaluated separately.",
     "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}},
]

PROTOCOL = (
    "You work on ONE shared task. Use current observations and public checks to choose your next action. "
    "At each handoff, another worker may continue your work. Reuse shared evidence; do not repeat disproven hypotheses. "
    "A finding must cite observed evidence IDs; your own assertion is not a verified fact. "
    "Use add_check for a small reproducible public test when useful. Preserve inputs, supplied bridges and tests. "
    "After a few requests the environment is checked and the next worker claims the resulting signal. "
    "Read full evidence with get_evidence if the board preview omits necessary details. "
    "Environment done, candidate submitted, and task success have distinct meanings. "
    "Use finish only after checking the requested deliverable and visible task state. "
    "All workers together have at most 36 model requests."
)


def tool_arguments(function):
    try:
        args = json.loads(function["arguments"])
    except json.JSONDecodeError:
        return None, "Malformed arguments. Send shorter valid JSON."
    if not isinstance(args, dict):
        return None, "Tool arguments must be a JSON object."
    spec = next((tool["function"]["parameters"] for tool in TOOLS
                 if tool["function"]["name"] == function["name"]), None)
    if spec is None:
        return None, "Unknown tool"
    missing = [name for name in spec["required"] if name not in args]
    if missing:
        return None, "Missing required arguments: " + ", ".join(missing)
    for name, value in args.items():
        field = spec["properties"].get(name)
        if field is None:
            continue
        if field["type"] == "string" and not isinstance(value, str):
            return None, name + " must be a string."
        if field["type"] == "array" and (not isinstance(value, list) or
                                         any(type(item) is not int for item in value)):
            return None, name + " must be an array of integer evidence IDs."
    return args, None


class EvidenceWorld:
    def __init__(self, directory, resume=False):
        self.db = sqlite3.connect(directory / "colony.sqlite3")
        if not resume:
            self.db.executescript("""
            CREATE TABLE state (revision INTEGER, calls INTEGER);
            INSERT INTO state VALUES (0, 0);
            CREATE TABLE evidence (id INTEGER PRIMARY KEY, worker INTEGER, revision INTEGER, kind TEXT, payload TEXT);
            CREATE TABLE signals (name TEXT PRIMARY KEY, evidence INTEGER, priority INTEGER);
            CREATE TABLE claims (id INTEGER PRIMARY KEY, worker INTEGER, signal TEXT, revision INTEGER);
        """)
        self.directory = directory
        self.event("resumed" if resume else "started")

    def event(self, event, **payload):
        with (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": event, **payload}, ensure_ascii=False) + "\n")

    def state(self):
        return self.db.execute("SELECT revision, calls FROM state").fetchone()

    def consume(self, limit):
        with self.db:
            if self.state()[1] >= limit:
                return False
            self.db.execute("UPDATE state SET calls = calls + 1")
        return True

    def add(self, worker, kind, payload):
        with self.db:
            cursor = self.db.execute("INSERT INTO evidence(worker, revision, kind, payload) VALUES (?, ?, ?, ?)",
                                     (worker, self.state()[0], kind, json.dumps(payload, ensure_ascii=False)))
        self.event("evidence", id=cursor.lastrowid, worker=worker, revision=self.state()[0], kind=kind, payload=payload)
        return cursor.lastrowid

    def read(self, ids):
        result = []
        for identifier in ids:
            row = self.db.execute("SELECT worker, revision, kind, payload FROM evidence WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise ValueError(f"Unknown evidence ID {identifier}")
            result.append(dict(id=identifier, worker=row[0], revision=row[1], kind=row[2], payload=json.loads(row[3])))
        return result

    def signal(self, name, evidence, priority):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO signals VALUES (?, ?, ?)", (name, evidence, priority))

    def resolve(self, name):
        with self.db:
            self.db.execute("DELETE FROM signals WHERE name=?", (name,))

    def claim(self, worker):
        row = self.db.execute("SELECT name, evidence FROM signals ORDER BY priority DESC, name LIMIT 1").fetchone()
        signal, evidence = row if row else ("advance-goal", None)
        with self.db:
            self.db.execute("INSERT INTO claims(worker, signal, revision) VALUES (?, ?, ?)", (worker, signal, self.state()[0]))
        self.event("claimed", worker=worker, signal=signal, revision=self.state()[0], evidence=evidence)
        return dict(signal=signal, evidence=evidence, revision=self.state()[0])

    def board(self):
        ids = [row[0] for row in self.db.execute("SELECT id FROM evidence ORDER BY id DESC LIMIT 24")][::-1]
        rows = self.read(ids)
        for row in rows:
            preview = json.dumps(row.pop("payload"), ensure_ascii=False)
            row["preview"] = preview[:1200]
            row["truncated"] = len(preview) > 1200
        return dict(revision=self.state()[0], calls_used=self.state()[1], evidence=rows)


def run_colony(instruction, model, execute, check, output_dir, *, system="", workers=3,
               max_calls=36, quantum=4, wall_seconds=900, resume=None):
    """Run serial, leased work segments in one environment with shared evidence.

    execute(command) returns {exit, output}; check() returns public check records
    with name/status (pass, fail, unknown). Neither callback receives hidden answers.
    Workers have private histories and consume one common request budget. Environment
    actions are serialized, including for stateful simulators. Checks are included in time.
    """
    if not 1 <= workers <= 3 or max_calls < 1 or quantum < 1:
        raise ValueError("workers must be 1..3; budgets must be positive")
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    world = EvidenceWorld(directory, resume=resume is not None)
    histories = {i: [{"role": "system", "content": system + "\n\n" + PROTOCOL},
                     {"role": "user", "content": instruction}] for i in range(1, workers + 1)}
    custom_checks = {}
    started = perf_counter()
    model_seconds = tool_seconds = 0.0
    terminal_calls = check_runs = handoffs = 0
    status = "call_budget_exhausted"
    participation = {i: 0 for i in histories}
    worker = 1
    last_checks = []
    prior_seconds = 0.0
    resumed_job = None
    segment_limit = quantum
    if resume is not None:
        histories = resume["histories"]
        custom_checks = resume["custom_checks"]
        worker = resume["worker"]
        resumed_job = resume["job"]
        segment_limit = resume["segment_remaining"]
        previous = resume["summary"]
        prior_seconds = previous["seconds"]
        participation = {int(i): calls for i, calls in previous["calls_by_worker"].items()}
        model_seconds, tool_seconds = previous["model_client_seconds"], previous["tool_seconds"]
        terminal_calls, check_runs, handoffs = previous["terminal_calls"], previous["public_check_runs"], previous["handoffs"]
        last_checks = previous["final_public_checks"]

    def public_checks():
        nonlocal tool_seconds, check_runs, last_checks
        began = perf_counter()
        records = check()
        for name, command in custom_checks.items():
            result = execute(command)
            records.append(dict(name="worker-test:" + name, command=command,
                                status="pass" if result["exit"] == 0 else "fail", **result))
        tool_seconds += perf_counter() - began
        check_runs += 1
        for record in records:
            identifier = world.add(0, "public_check", record)
            signal = "check:" + record["name"]
            if record["status"] == "fail":
                world.signal(signal, identifier, 10)
            else:
                world.resolve(signal)
        last_checks = records
        return records

    try:
        while world.state()[1] < max_calls:
            if prior_seconds + perf_counter() - started >= wall_seconds:
                status = "wall_time_exhausted"
                break
            messages = histories[worker]
            if resumed_job is not None:
                job, resumed_job = resumed_job, None
            else:
                job = world.claim(worker)
                segment_limit = quantum
                messages.append({"role": "user", "content": json.dumps({"claimed_work": job, "shared_world": world.board()}, ensure_ascii=False)})
            finished = False
            for _ in range(segment_limit):
                if prior_seconds + perf_counter() - started >= wall_seconds:
                    status = "wall_time_exhausted"
                    break
                if not world.consume(max_calls):
                    break
                participation[worker] += 1
                began = perf_counter()
                reply = model.generate(messages, tools=TOOLS, tool_choice="required")
                model_seconds += perf_counter() - began
                world.event("model_replied", worker=worker, request=world.state()[1], text=reply.text,
                            tool_calls=reply.tool_calls, usage=reply.usage)
                if not reply.tool_calls:
                    messages.extend([{"role": "assistant", "content": reply.text},
                                     {"role": "user", "content": "Use a provided tool to proceed."}])
                    continue
                messages.append({"role": "assistant", "content": reply.text or None, "tool_calls": reply.tool_calls})
                yield_work = False
                for call_index, call in enumerate(reply.tool_calls):
                    function = call["function"]
                    args, argument_error = tool_arguments(function)
                    if argument_error is not None:
                        result = {"error": argument_error}
                    else:
                        name = function["name"]
                        if name == "terminal":
                            revision = world.state()[0]
                            began = perf_counter()
                            result = execute(args["command"])
                            tool_seconds += perf_counter() - began
                            terminal_calls += 1
                            result["output"] = result["output"][:10000]
                            with world.db:
                                world.db.execute("UPDATE state SET revision=revision+1 WHERE revision=?", (revision,))
                            identifier = world.add(worker, "observation", {"command": args["command"], **result})
                            result = {"evidence_id": identifier, **result}
                            if result["exit"]:
                                world.signal("terminal-error", identifier, 5)
                        elif name == "get_evidence":
                            try:
                                result = {"evidence": world.read(args["ids"])}
                                world.event("evidence_read", worker=worker, ids=args["ids"])
                            except ValueError as exc:
                                result = {"error": str(exc)}
                        elif name == "publish_evidence":
                            try:
                                world.read(args["evidence_ids"])
                            except ValueError as exc:
                                result = {"error": str(exc)}
                            else:
                                identifier = world.add(worker, "finding", {**args, "verification": "worker_claim_with_observation_references"})
                                result = {"evidence_id": identifier, "yielded": True}
                                yield_work = True
                        elif name == "add_check":
                            custom_checks[args["name"]] = args["command"]
                            world.add(worker, "check_registered", args)
                            result = {"registered": args["name"], "checks": public_checks()}
                        elif name == "finish":
                            if call_index != len(reply.tool_calls) - 1:
                                result = {"error": "finish must be the last tool call; run actions before requesting delivery."}
                            else:
                                records = public_checks()
                                finished = not any(record["status"] == "fail" for record in records)
                                result = {"candidate_delivered": finished, "public_checks": records,
                                          "hidden_success": "not_available_to_workers"}
                                world.event("delivery_requested", worker=worker, accepted=finished, summary=args["summary"])
                                yield_work = True
                        else:
                            result = {"error": "Unknown tool"}
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result, ensure_ascii=False)})
                if finished or yield_work:
                    break
            if finished:
                status = "candidate_delivered"
                break
            if status == "wall_time_exhausted":
                break
            world.resolve(job["signal"])
            public_checks()
            next_worker = min(participation, key=lambda i: (participation[i], i))
            if next_worker != worker:
                handoffs += 1
                world.event("handoff", previous=worker, worker=next_worker, shared_revision=world.state()[0])
            worker = next_worker
    except ModelError as exc:
        status = "model_error"
        world.event("model_error", reason=str(exc))
    finally:
        report = dict(status=status, workers=workers, calls=world.state()[1], calls_by_worker=participation,
                      handoffs=handoffs, evidence_count=world.db.execute("SELECT count(*) FROM evidence").fetchone()[0],
                      public_check_runs=check_runs, final_public_checks=last_checks,
                      terminal_calls=terminal_calls, model_client_seconds=round(model_seconds, 4),
                      tool_seconds=round(tool_seconds, 4), seconds=round(prior_seconds + perf_counter() - started, 4))
        world.event("run_finished", **report)
        world.db.close()
        (directory / "colony-summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
