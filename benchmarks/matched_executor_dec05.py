"""One terminal/model loop shared verbatim by the new Ant and LoopX arms."""

import json
from hashlib import sha256
from time import perf_counter

from ant_swarm import CompatibleModel, Reply, Task, run
from ant_swarm.world import Signal
from .compare_swepro import SYSTEM, TOOLS
from .usable_agents import OUTPUT, execute, write_json


def episode(arm, name, *, suite, max_calls=36):
    total_started = perf_counter()
    state = suite.start(arm, name)
    setup_seconds = perf_counter() - total_started
    directory = OUTPUT / arm / name
    model = CompatibleModel(f"http://127.0.0.1:8769/{arm}/{name}/v1", "deepseek-flash",
                            api_key="local-benchmark", max_tokens=3072, timeout=100, no_thinking=True)
    case = suite.cases()[name]
    messages = [{"role": "system", "content": case.get("system", SYSTEM)},
                {"role": "user", "content": case["instruction"]}]
    protocol = {"messages": messages, "tools": TOOLS, "tool_choice": "required",
                "model": "deepseek-flash", "thinking": "disabled", "max_output_tokens": 3072,
                "terminal_timeout": case.get("terminal_timeout", 60)}
    protocol_hash = sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()
    write_json(directory / "executor-protocol.json", {"sha256": protocol_hash, **protocol})
    started = perf_counter()
    model_seconds = tool_seconds = 0.0
    terminal_calls = 0
    status = "call_budget_exhausted"
    model_calls = 0
    for turn in range(1, max_calls + 1):
        if perf_counter() - started >= 900:
            status = 'wall_time_exhausted'
            break
        began = perf_counter()
        model_calls += 1
        reply = model.generate(messages, tools=TOOLS, tool_choice="required")
        model_seconds += perf_counter() - began
        record = {"turn": turn, "text": reply.text, "tool_calls": reply.tool_calls, "usage": reply.usage}
        with (directory / "trajectory.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(record) + "\n")
        if not reply.tool_calls:
            messages.extend([{"role": "assistant", "content": reply.text},
                             {"role": "user", "content": "Use terminal or finish to proceed."}])
            continue
        messages.append({"role": "assistant", "content": reply.text or None, "tool_calls": reply.tool_calls})
        for call in reply.tool_calls:
            try:
                args = json.loads(call["function"]["arguments"])
            except json.JSONDecodeError:
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": "Tool arguments were truncated or malformed. Send a shorter valid JSON object."})
                continue
            if call["function"]["name"] == "finish":
                status = "finished"
                result = {"output": "Submitted."}
            else:
                began = perf_counter()
                result = execute(state["container"], args["command"], timeout=case.get("terminal_timeout", 60))
                tool_seconds += perf_counter() - began
                terminal_calls += 1
                result["output"] = result["output"][:10000]
                with (directory / "trajectory.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps({"event": "terminal", "turn": turn, "result": result}) + "\n")
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
        if status == "finished":
            break
    report = {"architecture": arm, "executor": "matched-terminal-v1", "status": status, "calls": model_calls,
              "seconds": round(perf_counter() - started, 4),
              "fixture_setup_seconds": round(setup_seconds, 4),
              "model_client_seconds": round(model_seconds, 4), "tool_seconds": round(tool_seconds, 4),
              "terminal_calls": terminal_calls, "case_wall_seconds": round(perf_counter() - total_started, 4)}
    report["initial_request_sha256"] = protocol_hash
    write_json(directory / "episode.json", report)
    return Reply(json.dumps({"content": report}), model="coding-worker")


def ant(names, *, suite):
    task = Task({name: {} for name in names}, tuple(names),
                lambda contents: [Signal(name, "Solve the public coding task") for name in names if not contents[name]])

    class Worker:
        def generate(self, messages):
            return episode("ant-signals", json.loads(messages[1]["content"])["target"], suite=suite)

    started = perf_counter()
    report = run(task, Worker(), OUTPUT / f"ant-scheduler-{names[0]}", workers=3, max_calls=len(names))
    report["campaign_wall_seconds"] = round(perf_counter() - started, 4)
    write_json(OUTPUT / f"ant-scheduler-{names[0]}" / "summary.json", report)
    return report
