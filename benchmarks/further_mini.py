"""The same native mini agent, with the new domains' declared terminal timeout."""

from pathlib import Path
from time import perf_counter

from .usable_agents import OUTPUT, write_json


def run(name, *, suite):
    total_started = perf_counter()
    import yaml
    import minisweagent
    from minisweagent.agents.default import DefaultAgent
    from minisweagent.environments.docker import DockerEnvironment
    from minisweagent.models.litellm_model import LitellmModel

    fixture_started = perf_counter()
    state = suite.start("mini-swe-native", name)
    fixture_seconds = perf_counter() - fixture_started
    directory = OUTPUT / "mini-swe-native" / name
    case = suite.cases()[name]

    class AttachedDocker(DockerEnvironment):
        def _start_container(self):
            self.container_id = state["container"]

    config = yaml.safe_load((Path(minisweagent.__file__).parent / "config/mini.yaml").read_text())
    config["agent"].pop("mode", None)
    config["agent"].update(step_limit=36, cost_limit=0, wall_time_limit_seconds=900,
                           output_path=directory / "trajectory.json")
    model = LitellmModel(**(config["model"] | {"model_name": "openai/deepseek-flash", "cost_tracking": "ignore_errors",
        "model_kwargs": {"api_base": f"http://127.0.0.1:8769/mini-swe-native/{name}/v1", "api_key": "local-benchmark",
                         "timeout": 100, "num_retries": 0, "max_tokens": 3072,
                         "extra_body": {"thinking": {"type": "disabled"}}}}))
    env = AttachedDocker(image=case["image"], cwd="/app", timeout=case["terminal_timeout"])
    began = perf_counter()
    try:
        result = DefaultAgent(model, env, **config["agent"]).run(case["instruction"])
        write_json(directory / "episode.json", {"architecture": "mini-swe-agent-2.4.6", "result": result,
            "seconds": round(perf_counter() - began, 4), "fixture_setup_seconds": round(fixture_seconds, 4),
            "case_wall_seconds": round(perf_counter() - total_started, 4)})
    finally:
        env.container_id = None
