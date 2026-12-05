"""Export scored task records without filling missing model or timing data."""

import csv
from datetime import datetime

from .further_suite import OUTPUT, cases
from .summarize_further import ARMS, origins, read, requests, summarize, usage


def export():
    assert not summarize()["missing_new"]
    rows = []
    for arm in ARMS:
        for name, case in cases().items():
            if name.startswith("legacy-"):
                continue
            directory = origins(arm, name, case)
            grade, episode = [read(directory / f) for f in ("grade.json", "episode.json")]
            elapsed = episode.get("seconds")
            if arm == "codex-multi":
                start_key, end_key = (("start_utc", "end_utc") if case["benchmark"] in ("scienceworld", "appworld")
                                      else ("started_at_utc", "finished_at_utc"))
                elapsed = (datetime.fromisoformat(episode[end_key].replace("Z", "+00:00"))
                           - datetime.fromisoformat(episode[start_key].replace("Z", "+00:00"))).total_seconds()
            measured = None if arm == "codex-multi" else usage(requests(directory))
            tokens = {} if measured is None else measured["usage"]
            rows.append({"arm": arm, "benchmark": case["benchmark"], "case": name,
                         "resolved": grade["resolved"], "passed": grade["tests"]["passed"],
                         "tests": grade["tests"]["tests"], "environment_steps": grade.get("steps"),
                         "native_episode_seconds": elapsed, "case_wall_seconds": episode.get("case_wall_seconds"),
                         "fixture_setup_seconds": episode.get("fixture_setup_seconds"),
                         "requests": None if measured is None else measured["requests"],
                         "model_seconds_sum": None if measured is None else measured["model_seconds_sum"],
                         "prompt_tokens": tokens.get("prompt_tokens"), "completion_tokens": tokens.get("completion_tokens"),
                         "total_tokens": tokens.get("total_tokens"),
                         "estimated_yuan_known_usage": None if measured is None else measured["estimated_yuan_known_usage"],
                         "requests_without_usage": None if measured is None else measured["requests_without_usage"],
                         "source_directory": str(directory)})
    path = OUTPUT / "all36-case-metrics.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print("Exported", len(rows), "task records to", path)


if __name__ == "__main__":
    export()
