"""Online transfer estimates. State contains only decaying counters, never payloads."""

import json
import math
from dataclasses import dataclass, field


def estimate(text):
    """Approximate prompt tokens, including JSON escapes. No remote tokenizer."""
    body = json.dumps(text, ensure_ascii=False)
    return math.ceil(sum(1 if ord(c) < 128 else 4 for c in body) / 4)


@dataclass
class Trails:
    values: dict = field(default_factory=dict)
    reentry: float = 512

    def probability(self, key):
        hit, miss = self.values.get(key, (0, 0))
        return (0.5 + hit) / (2 + hit + miss)

    def observe(self, key, *, used, accepted):
        """Count positive demand only for a successfully delivered consumer."""
        hit, miss = self.values.get(key, (0, 0))
        useful = used and accepted
        self.values[key] = (0.65 * hit + int(useful), 0.65 * miss + int(not useful))

    def calibrate(self, prompt_tokens):
        if prompt_tokens:
            self.reentry = 0.5 * (self.reentry + prompt_tokens)


def route(inputs, mode, *, trails=None, learn=True, scope="", remaining=4, price=None):
    """Rank only permitted edges. Compare expected token spend for a single handoff."""
    trails = trails or Trails()
    cost = trails.reentry if price is None else price
    choices = {}
    for key, (label, text) in inputs.items():
        probability = trails.probability(scope + key) if learn else 0.25
        size = len(text.encode())
        body = estimate(text) + 3
        # Both modes pay for the index. A read repeats the decision envelope.
        deferred = probability * (math.ceil(max(1, len(text)) / 8000) * cost + body)
        if mode == "dynamic":
            inline = remaining <= 1 or body <= deferred
        else:
            inline = mode == "inline" or (mode == "auto" and size <= 600)
        choices[key] = dict(
            inline=inline, probability=round(probability, 4), send=body, fetch=round(deferred, 2)
        )
    if learn:
        return dict(sorted(choices.items(), key=lambda item: -item[1]["probability"]))
    return choices


def next_ready(pending, nodes, states, trails):
    """Prioritize the number and past demand of downstream links among ready stages."""
    ready = [k for k in pending if all(r.split(":")[0] not in pending for r in nodes[k]["inputs"])]
    eligible = [
        k
        for k in ready
        if all(states[r.split(":")[0]]["status"] == "candidate_delivered" for r in nodes[k]["inputs"])
    ]
    if not eligible:
        return ready[0]

    def priority(k):
        return sum(
            1 + trails.probability(child + "/" + ref)
            for child in pending
            for ref in nodes[child]["inputs"]
            if ref.split(":")[0] == k
        )

    return max(eligible, key=priority)
