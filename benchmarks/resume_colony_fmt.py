"""Continue the interrupted first fmt turn from recorded messages, without resampling."""

import json
from datetime import UTC, datetime

from ant_swarm import CompatibleModel, run_colony
from ant_swarm.colony import tool_arguments
from . import colony_suite
from .colony_public_checks import public_checks
from .usable_agents import OUTPUT, execute, write_json


def main():
    name = "swe-multilingual-fmtlib__fmt-3272"
    directory = OUTPUT / "ant-colony" / name
    previous = json.loads((directory / "interrupted-summary.json").read_text())
    assert previous["calls"] == 1
    assert len(list(directory.glob("request-*.json"))) == 1
    state = json.loads((directory / "environment.json").read_text())
    request = json.loads((directory / "request-01.json").read_text())
    response = json.loads((directory / "response-01.json").read_text())["choices"][0]["message"]
    events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines()]
    observations = [e for e in events if e["event"] == "evidence"]
    assert len(response["tool_calls"]) == 2 and len(observations) == 1
    assert response["tool_calls"][0]["function"]["name"] == "terminal"
    assert response["tool_calls"][1]["function"] == {"name": "get_evidence", "arguments": "{}"}
    messages = request["messages"]
    job = json.loads(messages[-1]["content"])["claimed_work"]
    base_messages = json.loads(json.dumps(messages[:2]))
    messages.append(dict(role="assistant", content=response.get("content") or None, tool_calls=response["tool_calls"]))
    observation = observations[0]
    payload = observation["payload"]
    messages.append(dict(role="tool", tool_call_id=response["tool_calls"][0]["id"], content=json.dumps(
        dict(evidence_id=observation["id"], exit=payload["exit"], output=payload["output"]), ensure_ascii=False)))
    args, error = tool_arguments(response["tool_calls"][1]["function"])
    assert args is None and error == "Missing required arguments: ids"
    messages.append(dict(role="tool", tool_call_id=response["tool_calls"][1]["id"],
                         content=json.dumps({"error": error}, ensure_ascii=False)))
    resume = dict(histories={1: messages, 2: base_messages, 3: json.loads(json.dumps(base_messages))},
                  custom_checks={}, worker=1, job=job, segment_remaining=3, summary=previous)
    write_json(directory / "recovery-state.json", resume)
    record = dict(case=name, spent_requests_preserved=1, remaining_requests=35,
                  terminal_reexecuted=False, prior_observation_restored_from_evidence_id=observation["id"],
                  response_reused_without_resampling=True, resumed_at_utc=datetime.now(UTC).isoformat(),
                  case_wall_seconds=None, fixture_setup_seconds=None,
                  missing_timings_reason="Interrupted controller did not persist its setup timer; active episode seconds are retained and resumed.")
    write_json(OUTPUT / "fmt-recovery.json", record)
    case = colony_suite.cases()[name]

    def terminal(command):
        return execute(state["container"], command, timeout=case["terminal_timeout"])

    model = CompatibleModel(f"http://127.0.0.1:8769/ant-colony/{name}/v1", "deepseek-flash",
                            api_key="local-benchmark", max_tokens=3072, timeout=100, no_thinking=True)
    report = run_colony(case["instruction"], model, terminal, lambda: public_checks(case, terminal),
                        directory, workers=3, resume=resume)
    report.update(architecture="ant-colony", executor="shared-evidence-v1", fixture_setup_seconds=None,
                  case_wall_seconds=None, recovered=True, recovery_record="fmt-recovery.json")
    write_json(directory / "episode.json", report)
    print("RESUMED fmt, cumulative requests", report["calls"], flush=True)


if __name__ == "__main__":
    main()
