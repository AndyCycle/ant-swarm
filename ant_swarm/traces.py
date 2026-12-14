"""Project measured state into one current view, without peer-written reports."""

import json

COMMAND_LIMIT = 280
OUTPUT_LIMIT = 720
RECORD_PROTOCOL = (
    " Only the latest claim is current. keep lists unchanged action IDs from the preceding claim. "
    "Actions are [id,revision,worker,exit,command,optional truncated]. Lines starting with | are output data."
)


def _excerpt(text, limit):
    if len(text) <= limit:
        return text
    # Preserve trailing errors and the final result of long commands.
    tail = limit // 3
    return text[:limit - tail] + " … " + text[-tail:]


def _receipt(row):
    data = row["payload"]
    item = {key: row[key] for key in ("id", "revision", "worker")}
    for key in ("name", "status", "exit"):
        if key in data:
            item[key] = data[key]
    for key, size in (("command", COMMAND_LIMIT), ("output", OUTPUT_LIMIT)):
        if key in data:
            item[key] = _excerpt(data[key], size)
            if len(data[key]) > size:
                item["truncated"] = True
    return item


def encode_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def wire_size(value):
    return len(encode_json(value).encode("utf-8"))


def encode_records(snapshot, previous=None):
    """Describe one current claim. Only a consecutive renewal may refer to its base."""
    job = snapshot["claimed_work"]
    shared = snapshot["shared_world"]
    prior = {r["id"]: r for r in previous["shared_world"]["evidence"]} if previous else {}
    header = dict(claimed_work=job, calls_left=snapshot["calls_left"], through_id=shared["through_id"], checks=[])
    lines = []
    for r in shared["evidence"]:
        if not r["worker"]:
            header["checks"].append(r)
        elif r["id"] != job["evidence"] and prior.get(r["id"]) == r:
            header.setdefault("keep", []).append(r["id"])
        else:
            fields = [r[k] for k in ("id", "revision", "worker", "exit", "command")]
            if r.get("truncated"):
                fields.append(True)
            lines.append(encode_json(fields))
            lines.append("|" + r["output"].replace("\n", "\n|"))
    return "\n".join([encode_json(header), *lines])


def decode_records(text, previous=None):
    """Recover the exact current view for a programmatic worker or a replay."""
    first, *lines = text.split("\n")
    header = json.loads(first)
    items = header.pop("checks")
    if "keep" in header:
        prior = {r["id"]: r for r in previous["shared_world"]["evidence"]}
        items.extend(prior[i] for i in header.pop("keep"))
    i = 0
    while i < len(lines):
        identifier, revision, worker, exit_code, command, *cut = json.loads(lines[i])
        i += 1
        output = []
        while i < len(lines) and lines[i].startswith("|"):
            output.append(lines[i][1:])
            i += 1
        item = dict(id=identifier, revision=revision, worker=worker, exit=exit_code,
                    command=command, output="\n".join(output))
        if cut:
            item["truncated"] = True
        items.append(item)
    items.sort(key=lambda r: r["id"])
    header["shared_world"] = dict(evidence=items, through_id=header.pop("through_id"))
    return header


def pack_receipts(items, rows, pinned, *, restore=True):
    """Spend only the existing UTF-8 preview budget, favoring recent complete actions.

    Only fields already cut short can lend bytes. Public checks, the active
    signal's evidence and all complete fields remain intact. Lists keep their
    original order, so references work identically in both layouts.
    """
    data = {r["id"]: r["payload"] for r in rows}
    packed = list(items)
    choices = []
    available = 0
    for i, item in enumerate(items):
        if not item.get("truncated") or not item["worker"] or item["id"] == pinned:
            continue
        raw = data[item["id"]]
        small = item.copy()
        if len(raw["command"]) > COMMAND_LIMIT:
            small["command"] = _excerpt(raw["command"], 110)
        if len(raw["output"]) > OUTPUT_LIMIT:
            small["output"] = _excerpt(raw["output"], 180)
        whole = dict(item, command=raw["command"], output=raw["output"])
        del whole["truncated"]
        packed[i] = small
        saved = wire_size(item) - wire_size(small)
        available += saved
        choices.append((i, whole, wire_size(whole) - wire_size(small), saved))
    for i, whole, cost, _ in reversed(choices):
        if cost <= available:
            packed[i] = whole
            available -= cost
    if not restore:
        return packed
    # Restore the longer previews whenever the remaining bytes permit it.
    for i, _, _, saved in reversed(choices):
        if packed[i].get("truncated") and saved <= available:
            packed[i] = items[i]
            available -= saved
    return packed


def view(rows, job, worker, remaining, *, pack=False, count_tokens=None, encode=encode_json):
    """Show the current checks and eight recent distinct external observations.

    The outstanding signal's evidence is pinned even if it is older or local.
    A worker retains its own tool results in its private history.
    """
    actions, checks, seen = [], {}, set()
    for row in reversed(rows):
        data = row["payload"]
        if row["kind"] == "public_check":
            checks.setdefault(data["name"], row)
        elif row["kind"] == "observation" and row["worker"] != worker and len(actions) < 8:
            key = (data["command"], data["exit"], data["output"])
            if key not in seen:
                actions.append(row)
                seen.add(key)
    selected = actions + list(checks.values())
    if job["evidence"] is not None and all(r["id"] != job["evidence"] for r in selected):
        selected.append(next(r for r in rows if r["id"] == job["evidence"]))
    items = [_receipt(r) for r in sorted(selected, key=lambda r: r["id"])]
    snapshot = {
        "claimed_work": job,
        "calls_left": remaining,
        "shared_world": {
            "evidence": items,
            "through_id": rows[-1]["id"] if rows else 0,
        },
    }
    if not pack:
        return snapshot
    original = encode(snapshot)
    byte_limit = len(original.encode("utf-8"))
    token_limit = count_tokens(original) if count_tokens is not None else None
    for restore in (True, False):
        packed = pack_receipts(items, selected, job["evidence"], restore=restore)
        snapshot["shared_world"]["evidence"] = packed
        if packed == items:
            return snapshot
        text = encode(snapshot)
        if (len(text.encode("utf-8")) <= byte_limit
                and (count_tokens is None or count_tokens(text) <= token_limit)):
            return snapshot
    snapshot["shared_world"]["evidence"] = items
    return snapshot


def present(messages, snapshot, *, encode=encode_json, retain_base=False):
    """Keep only this lease's board frames. Never split a tool call/result pair."""
    if not retain_base:
        messages[2:] = [m for m in messages[2:] if not (
            m["role"] == "user" and m["content"].startswith('{"claimed_work":')
        )]
    messages.append({"role": "user", "content": encode(snapshot)})


def choose_worker(participation, worker, *, adaptive, renewed, blocked, observations, previous_checks, checks):
    """Renew once on fresh successful work. Hand stalled work to a different context."""
    if len(participation) == 1:
        return worker, "single_worker"
    other = min((i for i in participation if i != worker), key=lambda i: (participation[i], i))
    if not adaptive:
        return other, "quantum"
    if blocked:
        return other, "delivery_blocked"
    if renewed:
        return other, "lease_limit"
    if not observations or observations[-1]["exit"]:
        return other, "no_successful_action"
    if observations[-1] in observations[:-1]:
        return other, "repeated_action"
    failures = [(r["name"], r.get("output")) for r in previous_checks if r["status"] == "fail"]
    if any(r["status"] == "fail" and (r["name"], r.get("output")) in failures for r in checks):
        return other, "unchanged_failure"
    return worker, "fresh_action"
