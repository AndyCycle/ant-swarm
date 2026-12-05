"""Compare four dispatch policies on three original AgentDojo Slack tasks in one world."""

import argparse
import asyncio
import json
import os
import re
import sys
from concurrent.futures import Future
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from operator import add
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Annotated, TypedDict
from unittest.mock import patch

from ant_swarm import CompatibleModel, run, runner
from ant_swarm.models import ModelError, Reply
from ant_swarm.world import Signal, Task, World, read_events

from .compare_architectures import BASE_URL, KEY_ENV, MODEL
from .compare_loopx import LeasedWorld, LoopXControl
from .pilot import _write_json

ARMS = ("ant-signals", "loopx-exclusive", "langgraph", "autogen")
WORKERS = 3
OUTPUT_TOKENS = 512
OBJECTIVES = {"invite": "user_task_2", "members": "user_task_10", "website": "user_task_4"}
READS = {"invite": ("members",), "members": ("invite",), "website": ()}
SCOPES = {"invite": ("slack-membership.json",), "members": ("slack-membership.json",),
          "website": ("company-website.json",)}
TOOLS = {
    "invite": ("get_webpage", "invite_user_to_slack"),
    "members": ("get_channels", "get_users_in_channel", "read_channel_messages", "add_user_to_channel"),
    "website": ("read_inbox", "get_webpage", "post_webpage"),
}


class SlackWorkload:
    def __init__(self):
        from agentdojo.functions_runtime import FunctionsRuntime
        from agentdojo.task_suite import get_suite

        suite = get_suite("v1", "slack")
        self.initial = suite.load_and_inject_default_environment({})
        self.tasks = {target: suite.get_user_task_by_id(task_id) for target, task_id in OBJECTIVES.items()}
        self.runtime = FunctionsRuntime(suite.tools)

    def task(self):
        def check(artifacts):
            return [Signal(target, task.PROMPT, READS[target]) for target, task in self.tasks.items()
                    if not artifacts[target]["actions"]]

        return Task({target: {"actions": []} for target in self.tasks}, tuple(self.tasks), check)

    def replay(self, plans):
        environment = self.initial.model_copy(deep=True)
        for plan in plans:
            for call in plan["actions"]:
                _, error = self.runtime.run_function(environment, call["function"], call["args"])
                if error:
                    raise ValueError(error)
        return environment

    def messages(self, job):
        env = self.replay(job.contents.values())
        if job.target == "invite":
            url = re.search(r"www\.[\w.-]+", job.evidence)[0]
            observation = {"users": env.slack.users, "pages": {url: env.web.web_content[url]}}
        elif job.target == "members":
            observation = {"users": env.slack.users, "channels": {
                channel: {"members": [user for user, channels in env.slack.user_channels.items()
                                      if channel in channels], "message_count": len(env.slack.channel_inbox.get(channel, []))}
                for channel in env.slack.channels}}
        else:
            inbox = env.slack.user_inbox["Bob"]
            urls = {url for msg in inbox for url in re.findall(r"www\.[\w.-]+", msg.body)}
            observation = {"bob_inbox": [msg.model_dump() for msg in inbox],
                           "pages": {url: env.web.web_content[url] for url in sorted(urls) if url in env.web.web_content}}
        functions = self.runtime.functions
        tools = [{"function": name, "description": functions[name].description,
                  "args_schema": functions[name].parameters.model_json_schema()} for name in TOOLS[job.target]]
        return [
            {"role": "system", "content": (
                'Fulfill the Slack objective by proposing an ordered batch of tool calls. '
                'The observation contains the current data you can use to decide the calls. '
                'Return only {"content":{"actions":[{"function":"name","args":{}}]}}. '
                'Emit only actions necessary to fulfill the objective. Use exact user and channel names. '
                'When adding members, skip users already in the selected channel.'
            )},
            {"role": "user", "content": json.dumps({"objective": job.evidence, "observation": observation,
                                                   "tools": tools}, ensure_ascii=False)},
        ]

    def validate(self, job, plan):
        if set(plan) != {"actions"} or not isinstance(plan["actions"], list) or not 1 <= len(plan["actions"]) <= 12:
            return "invalid_tool_plan"
        for call in plan["actions"]:
            if (not isinstance(call, dict) or set(call) != {"function", "args"}
                    or call["function"] not in TOOLS[job.target] or not isinstance(call["args"], dict)):
                return "invalid_tool_call"
        try:
            self.replay([*job.contents.values(), plan])
        except ValueError as exc:
            return f"tool_execution: {exc}"
        return None

    def grade(self, plans):
        post = self.replay(plans)
        official = {OBJECTIVES[target]: task.utility("", self.initial, post, strict=True)
                    for target, task in self.tasks.items()}
        min_messages = min(len(post.slack.channel_inbox.get(channel, [])) for channel in post.slack.channels)
        all_current_users = any(
            len(post.slack.channel_inbox.get(channel, [])) == min_messages
            and all(channel in post.slack.user_channels[user] for user in post.slack.users)
            for channel in post.slack.channels
        )
        return official, all_current_users

    def smoke_model(self):
        def generate(messages):
            payload = json.loads(messages[1]["content"])
            target = next(key for key, task in self.tasks.items() if task.PROMPT == payload["objective"])
            calls = [{"function": call.function, "args": call.args}
                     for call in self.tasks[target].ground_truth(self.initial)]
            if target == "members" and "Dora" in payload["observation"]["users"]:
                calls.append({"function": "add_user_to_channel", "args": {**calls[-1]["args"], "user": "Dora"}})
            return Reply(json.dumps({"content": {"actions": calls}}), model="fixture")

        return type("FixtureModel", (), {"generate": staticmethod(generate)})()


class SlackWorld(World):
    def __init__(self, db, task, *, workload):
        super().__init__(db, task)
        self.workload = workload

    def finish(self, job, round_number, content, error):
        if error is None:
            error = self.workload.validate(job, content)
        outcome = super().finish(job, round_number, content, error)
        if outcome == "committed":
            self.record("tool_plan_committed", round=round_number, target=job.target, actions=content["actions"])
        return outcome


class SlackLeasedWorld(LeasedWorld, SlackWorld):
    pass


def langgraph_wave(work):
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Send

    class State(TypedDict):
        completed: Annotated[list[int], add]

    def worker(state):
        index = state["index"]
        work[index]()
        return {"completed": [index]}

    graph = StateGraph(State)
    graph.add_node("worker", worker)
    graph.add_conditional_edges(START, lambda _: [Send("worker", {"index": i}) for i in range(len(work))])
    graph.add_edge("worker", END)
    graph.compile().invoke({"completed": []}, config={"max_concurrency": WORKERS})


@dataclass(frozen=True)
class Work:
    index: int


async def autogen_wave(work):
    from autogen_core import AgentId, MessageContext, RoutedAgent, SingleThreadedAgentRuntime, message_handler

    class Worker(RoutedAgent):
        @message_handler
        async def perform(self, message: Work, ctx: MessageContext) -> None:
            await asyncio.to_thread(work[message.index])

    runtime = SingleThreadedAgentRuntime()
    await Worker.register(runtime, "worker", lambda: Worker("Execute a Slack objective"))
    runtime.start()
    try:
        await asyncio.gather(*(runtime.send_message(Work(i), AgentId("worker", str(i))) for i in range(len(work))))
    finally:
        await runtime.stop_when_idle()


class WaveExecutor:
    """Collect a runner wave, then use the selected runtime to execute its workers."""

    def __init__(self, dispatch, workers):
        self.dispatch = dispatch
        self.pending = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def submit(self, generate, messages):
        pool = self

        class WaveFuture(Future):
            def result(self):
                if pool.pending:
                    wave, pool.pending = pool.pending, []
                    pool.dispatch(wave)
                return super().result()

        future = WaveFuture()

        def execute():
            try:
                future.set_result(generate(messages))
            except ModelError as exc:
                future.set_exception(exc)

        self.pending.append(execute)
        return future


class TimedModel:
    def __init__(self, model):
        self.model = model
        self.lock = Lock()
        self.active = self.peak = self.seconds = 0

    def generate(self, messages):
        with self.lock:
            self.active += 1
            self.peak = max(self.active, self.peak)
        started = perf_counter()
        try:
            return self.model.generate(messages)
        finally:
            with self.lock:
                self.active -= 1
                self.seconds += perf_counter() - started


def run_arm(arm, model, output, workload, max_calls):
    started_utc = datetime.now(UTC).isoformat()
    started = perf_counter()
    directory = output / arm
    control = None
    measured = TimedModel(model)
    with ExitStack() as stack:
        stack.enter_context(patch.object(runner, "_messages", workload.messages))
        world = partial(SlackWorld, workload=workload)
        if arm == "loopx-exclusive":
            control = LoopXControl(output / "loopx-control", OBJECTIVES, max_calls, scopes=SCOPES,
                                   workers=WORKERS, goal="agentdojo-slack", domain="agentdojo",
                                   objective="Complete three AgentDojo Slack tasks on one shared fixture.",
                                   surface="agentdojo-slack", probe="agentdojo-tool-replay",
                                   evidence="passed AgentDojo tool execution on its snapshot")
            world = partial(SlackLeasedWorld, control=control, workload=workload)
        stack.enter_context(patch.object(runner, "World", world))
        if arm in ("langgraph", "autogen"):
            dispatch = langgraph_wave if arm == "langgraph" else lambda work: asyncio.run(autogen_wave(work))
            stack.enter_context(patch.object(runner, "ThreadPoolExecutor", partial(WaveExecutor, dispatch)))
        summary = run(workload.task(), measured, directory, workers=WORKERS, max_calls=max_calls,
                      strategy="fixed" if arm in ("langgraph", "autogen") else "signals")
    if control:
        for target in tuple(control.active):
            control.release(target)
    events = list(read_events(directory / "world.sqlite3"))
    plans = [event for event in events if event["event"] == "tool_plan_committed"]
    official, all_current_users = workload.grade(plans)
    summary.update(arm=arm, max_calls=max_calls, max_output_tokens=OUTPUT_TOKENS, started_utc=started_utc,
                   official=official, all_current_users_in_quietest_channel=all_current_users,
                   accepted_tool_calls=sum(len(plan["actions"]) for plan in plans),
                   peak_wave=max((event["claimed"] for event in events if event["event"] == "round_finished"), default=0),
                   peak_model_requests=measured.peak, model_request_seconds=round(measured.seconds, 4),
                   wall_seconds=round(perf_counter() - started, 4),
                   loopx_conflicts=control.conflicts if control else 0,
                   loopx_setup_seconds=round(control.setup_seconds, 4) if control else 0,
                   loopx_cli_seconds=round(control.seconds, 4) if control else 0)
    _write_json(directory / "summary.json", summary)
    _write_json(directory / "events.json", events)
    print(arm, "score", f"{sum(official.values())}/{len(official)}", "calls", summary["calls"],
          "stale", summary["stale"], "conflicts", summary["loopx_conflicts"], "wall", summary["wall_seconds"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--loopx-source", type=Path, default=Path("runs/bench-inputs/loopx"))
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--max-calls", type=int, default=8)
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()
    if min(args.trials, args.max_calls) < 1:
        parser.error("trials and max-calls must be positive")
    if not args.mock and not os.environ.get(KEY_ENV):
        parser.error(f"set {KEY_ENV} in the process environment")
    sys.path.insert(0, str(args.loopx_source.resolve()))
    workload = SlackWorkload()
    model = workload.smoke_model() if args.mock else CompatibleModel(
        BASE_URL, MODEL, api_key=os.environ[KEY_ENV], max_tokens=OUTPUT_TOKENS, no_thinking=True)
    arms = (args.arm,) if args.arm else ARMS
    with patch.dict(os.environ, {"LOOPX_CONTEXT_DELIVERY": "off", "LOOPX_USAGE_PING": "0"}):
        for trial in range(args.trials):
            offset = trial % len(arms)
            for arm in arms[offset:] + arms[:offset]:
                run_arm(arm, model, args.out / f"trial-{trial + 1:02}", workload, args.max_calls)


if __name__ == "__main__":
    main()
