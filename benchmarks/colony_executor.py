"""One-worker checks and three-worker collaboration share this exact executor."""

from time import perf_counter

from ant_swarm import CompatibleModel
from ant_swarm.colony import run_colony
from . import colony_suite
from .colony_public_checks import public_checks
from .compare_swepro import SYSTEM
from .usable_agents import OUTPUT, execute, write_json


def episode(arm, name):
    total = perf_counter()
    state = colony_suite.start(arm, name)
    setup = perf_counter() - total
    case = colony_suite.cases()[name]
    directory = OUTPUT / arm / name
    model = CompatibleModel(f"http://127.0.0.1:8769/{arm}/{name}/v1", "deepseek-flash",
                            api_key="local-benchmark", max_tokens=3072, timeout=100, no_thinking=True)

    def terminal(command):
        return execute(state["container"], command, timeout=case.get("terminal_timeout", 60))

    report = run_colony(case["instruction"], model, terminal, lambda: public_checks(case, terminal),
                        directory, system=case.get("system", SYSTEM), workers=1 if arm == "ant-checked" else 3)
    report.update(architecture=arm, executor="shared-evidence-v1", fixture_setup_seconds=round(setup, 4),
                  case_wall_seconds=round(perf_counter() - total, 4))
    write_json(directory / "episode.json", report)
    return report
