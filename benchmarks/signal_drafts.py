"""Generate initial candidates before gathering any review signals."""
from concurrent.futures import ThreadPoolExecutor

from ant_swarm import run_colony
from ant_swarm.codex_model import CodexModel
from . import coordination_fixtures as suite
from .coordination_terminal import terminal
from .run_coordination import checks
from .signal_fixtures import panels
from .usable_agents import OUTPUT, docker


def draft(job):
    name, case = job
    path = OUTPUT / "draft" / name
    if (path / "solution.py").is_file():
        return
    if path.exists():
        raise RuntimeError(f"Inspect partial draft {name}")
    state = suite.start("draft", name, case)
    with terminal(state["container"], case["terminal_timeout"]) as execute:
        result = run_colony(case["instruction"], CodexModel(), execute, lambda: checks(case, execute, "adaptive"),
                            path, system=case["system"].replace("36 model requests", "34 model requests"), workers=3, max_calls=34, quantum=4, coordination="adaptive")
    if result["status"] == "model_error":
        raise RuntimeError("Provider error, inspect before retrying")
    docker("cp", state["container"] + ":/app/solution.py", str(path / "solution.py"))
    docker("rm", "-f", state["container"])
    print(name, result["status"], result["calls"], flush=True)


if __name__ == "__main__":
    cases = list(panels()[1].items())
    with ThreadPoolExecutor(3) as pool:
        for start in range(0, len(cases), 3):
            list(pool.map(draft, cases[start:start + 3]))
