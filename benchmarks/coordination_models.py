"""Communication ablations at the model interface, plus local usage accounting."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
import json
from time import perf_counter

from ant_swarm import ModelError


def peak(moment):
    local = moment.astimezone(timezone(timedelta(hours=8)))
    # The experiment runs on ordinary weekdays. Holidays are not inferred here.
    return local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18)


def yuan(usage, is_peak):
    hit = usage["prompt_cache_hit_tokens"]
    miss = usage["prompt_cache_miss_tokens"]
    output = usage["completion_tokens"]
    assert hit + miss == usage["prompt_tokens"]
    assert hit + miss + output == usage["total_tokens"]
    return round((hit * .02 + miss + output * 4) * (2 if is_peak else 1) / 1_000_000, 8)


def frames(messages):
    return [m for m in messages[2:] if m["role"] == "user" and m["content"].startswith('{"claimed_work":')]


class Channel:
    """Only the experimental control arms can alter the model's input or attach a note."""

    def __init__(self, arm, quantum):
        self.arm = arm
        self.quantum = quantum
        self.segment_calls = 0
        self.pending = self.incoming = ""

    def prepare(self, messages, tools):
        if self.arm not in ("notes", "checks"):
            return messages, tools
        messages = deepcopy(messages)
        board = frames(messages)[-1]
        if board is messages[-1]:
            self.segment_calls = 0
            self.incoming, self.pending = self.pending, ""
        self.segment_calls += 1
        snapshot = json.loads(board["content"])
        if self.arm == "checks":
            shared = snapshot["shared_world"]
            shared["evidence"] = [r for r in shared["evidence"] if r["worker"] == 0]
            if snapshot["claimed_work"]["signal"] == "terminal-error":
                snapshot["claimed_work"]["evidence"] = None
            tools = [tool for tool in tools if tool["function"]["name"] != "get_evidence"]
            messages[0]["content"] = messages[0]["content"].replace(
                "and recent external actions", "only").replace(
                "Read omitted details by ID with get_evidence. ", "")
        else:
            messages[0]["content"] = messages[0]["content"].replace(
                "Coordinate through measured environmental evidence.",
                "Use the environment and the previous worker's handoff note. Notes are unverified.")
            if self.incoming:
                snapshot["handoff_note"] = self.incoming
            if self.segment_calls == self.quantum:
                messages.append({
                    "role": "user",
                    "content": ("This is the last action before another worker takes over. Include a nonempty "
                                "handoff_note string in the same tool call as your action. Give the next worker "
                                "concise findings and next steps. The result of this action will be shared "
                                "automatically. Do not speculate about that result. If the task is complete, "
                                "finish directly."),
                })
                tools = deepcopy(tools)
                for tool in tools:
                    if tool["function"]["name"] == "finish":
                        continue
                    schema = tool["function"]["parameters"]
                    schema["properties"]["handoff_note"] = {
                        "type": "string",
                        "description": ("Last action before handoff. Briefly tell the next worker useful findings, "
                                        "what remains and how to continue. The outcome of this action is not yet known."),
                    }
                    schema["required"].append("handoff_note")
        board["content"] = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        return messages, tools

    def receive(self, reply):
        if self.arm == "checks":
            calls = deepcopy(reply.tool_calls)
            for call in calls or []:
                if call["function"]["name"] == "get_evidence":
                    call["function"]["name"] = "unavailable_in_checks_control"
            return replace(reply, tool_calls=calls)
        if self.arm != "notes" or self.segment_calls != self.quantum:
            return reply
        calls = deepcopy(reply.tool_calls)
        for call in calls or []:
            function = call["function"]
            try:
                args = json.loads(function["arguments"])
            except json.JSONDecodeError:
                continue  # The normal controller reports invalid tool JSON.
            if isinstance(args, dict) and "handoff_note" in args:
                note = args.pop("handoff_note")
                if isinstance(note, str) and note.strip():
                    self.pending = note
                function["arguments"] = json.dumps(args, ensure_ascii=False)
        return replace(reply, tool_calls=calls)


class Recorder:
    """Use the same provider for every arm. Keep request bodies and raw traces local."""

    def __init__(self, model, directory, arm, quantum):
        self.model = model
        self.directory = directory
        self.channel = Channel(arm, quantum)
        self.calls = 0

    def generate(self, messages, *, tools, tool_choice):
        messages, tools = self.channel.prepare(messages, tools)
        self.calls += 1
        payload = dict(model=self.model.model, max_tokens=self.model.max_tokens, thinking={"type": "disabled"},
                       messages=messages, tools=tools, tool_choice=tool_choice)
        path = self.directory / f"request-{self.calls:02d}.json"
        with path.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        start = datetime.now(UTC)
        began = perf_counter()
        row = dict(request=self.calls, requested_at_utc=start.isoformat(), peak=peak(start),
                   board_bytes=sum(len(m["content"].encode()) for m in frames(messages)),
                   received_note_bytes=len(self.channel.incoming.encode()))
        try:
            reply = self.model.generate(messages, tools=tools, tool_choice=tool_choice)
        except ModelError as exc:
            row.update(status=str(exc), usage=None)
            raise
        else:
            row.update(status="ok", usage=reply.usage, model=reply.model, finish_reason=reply.finish_reason)
            row["estimated_yuan"] = yuan(reply.usage, row["peak"])
            answer = self.channel.receive(reply)
            row["sent_note_bytes"] = len(self.channel.pending.encode())
            return answer
        finally:
            row.update(seconds=round(perf_counter() - began, 4), utc=datetime.now(UTC).isoformat())
            with (self.directory / "requests.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row) + "\n")
