"""Project measured state into one current view, without peer-written reports."""

import json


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
    for key, size in (("command", 280), ("output", 720)):
        if key in data:
            item[key] = _excerpt(data[key], size)
            if len(data[key]) > size:
                item["truncated"] = True
    return item


def view(rows, job, worker, remaining):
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
    return {
        "claimed_work": job,
        "calls_left": remaining,
        "shared_world": {
            "evidence": [_receipt(r) for r in sorted(selected, key=lambda r: r["id"])],
            "through_id": rows[-1]["id"] if rows else 0,
        },
    }


def present(messages, snapshot):
    """Replace only previous board frames. Never split a tool call/result pair."""
    messages[2:] = [m for m in messages[2:] if not (
        m["role"] == "user" and m["content"].startswith('{"claimed_work":')
    )]
    messages.append({"role": "user", "content": json.dumps(
        snapshot, ensure_ascii=False, separators=(",", ":"))})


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
