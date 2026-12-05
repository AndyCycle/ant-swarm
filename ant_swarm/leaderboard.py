import json

from .models import Reply
from .world import Signal, Task


def _check(artifacts: dict[str, dict]) -> list[Signal]:
    field = artifacts["schema"]["score_field"]
    signals = []
    if artifacts["api_example"] != {"player": "Ada", field: 42}:
        signals.append(Signal("api_example", f"Keep player Ada and put the numeric score 42 under {field!r}.",
                              ("schema",)))
    if artifacts["badges"] != {"enabled": True}:
        signals.append(Signal("badges", "Set enabled to true."))
    if artifacts["leaderboard"] != {"field": field, "direction": "descending"}:
        signals.append(Signal("leaderboard", f"Rank by field {field!r} in descending direction.", ("schema",)))
    if artifacts["readme"] != {"text": f"The leaderboard ranks players by `{field}` (highest first)."}:
        signals.append(Signal("readme", f"Replace only the backticked field name with {field!r} in the text.",
                              ("schema",)))
    if artifacts["season_banner"] != {"label": "Season 1"}:
        signals.append(Signal("season_banner", "Set label to 'Season 1'."))
    return signals


def leaderboard_task() -> Task:
    return Task(
        artifacts={
            "schema": {"score_field": "score"},
            "api_example": {"player": "Ada", "score": 42},
            "badges": {"enabled": True},
            "leaderboard": {"field": "score", "direction": "ascending"},
            "readme": {"text": "The leaderboard ranks players by `score` (highest first)."},
            "season_banner": {"label": "Preseason"},
        },
        editable=("api_example", "badges", "leaderboard", "readme", "season_banner"),
        check=_check,
        migration={"schema": {"score_field": "points"}},
    )


class FakeModel:
    """A deterministic, offline model for the leaderboard fixture."""

    def generate(self, messages: list[dict[str, str]]) -> Reply:
        request = json.loads(messages[-1]["content"])
        target = request["target"]
        content = request["artifacts"][target]
        schema = request["artifacts"].get("schema")
        if target == "season_banner":
            content["label"] = "Season 1"
        elif target == "badges":
            content["enabled"] = True
        elif target == "leaderboard":
            content.update(field=schema["score_field"], direction="descending")
        elif target == "api_example":
            previous = next(key for key in content if key != "player")
            content[schema["score_field"]] = content.pop(previous)
        elif target == "readme":
            content["text"] = content["text"].replace("`score`", f"`{schema['score_field']}`")
        return Reply(json.dumps({"content": content}), model="fake")
