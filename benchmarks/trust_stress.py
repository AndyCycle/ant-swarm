"""Synthetic observation traces. They are never scored as benchmark tasks."""
import json
from itertools import product

from ant_swarm.trust import Policy, signals


def stress():
    task = "Return the sum of all values."
    a = dict(normal_quote=task, normal="assert f([1]) == 1", boundary_quote=task, boundary="assert f([]) == 0")
    b = dict(normal="assert f([2]) == 2", boundary="assert f([0]) == 0")
    ok = {"exit": 0, "output": ""}
    mismatch = {"exit": 1, "output": "AssertionError: wrong sum"}
    fixture = {"exit": 1, "output": "NameError: missing_fixture"}

    def pair(first, second, slot="normal"):
        return {k: {**dict(normal=ok, boundary=ok), slot: result}
                for k, result in [("a", first), ("b", second)]}

    fail = pair(mismatch, mismatch)
    one = pair(mismatch, ok)
    clear = pair(ok, ok)
    broken = pair(fixture, fixture)
    cases = [
        ("ungrounded", False, fail, fail, dict(a, normal_quote="must round down"), b),
        ("broken_fixture", False, broken, broken, a, b),
        ("one_false", False, one, one, a, b),
        ("copied", False, fail, fail, a, a),
        ("resolved", False, fail, clear, a, b),
        ("transient", False, clear, fail, a, b),
        ("persistent_bug", True, fail, fail, a, b),
        ("regression", True, clear, fail, a, b),
        ("narrow_bug", True, one, one, a, b),
        ("different_slot", True, fail, pair(mismatch, mismatch, "boundary"), a, b),
    ]
    rows = {}
    for name, expected, old, new, left, right in cases:
        row = {"expected": expected}
        for flags in product([False, True], repeat=3):
            key = "".join(k for k, on in zip("TXP", flags) if on) or "raw"
            posted, _ = signals(Policy(*flags), task, left, right, old, new, changed=True)
            row[key] = bool(posted)
        rows[name] = row
    return rows


if __name__ == "__main__":
    print(json.dumps(stress(), indent=2))
