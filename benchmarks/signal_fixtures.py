"""Additional BigCodeBench cases from the local, pre-screened pool."""
from concurrent.futures import ThreadPoolExecutor

from . import coordination_fixtures as suite
from .usable_agents import OUTPUT, write_json


def prepare():
    pool = suite.INPUTS / "bigcode-private"
    rows = suite.read(pool / "bigcodebench-hidden.json")
    used = {c["task_id"] for c in [*suite.holdout().values(), *suite.development().values()]}
    template = next(c for c in suite.holdout().values() if c["benchmark"] == "bigcodebench-hard")
    suffix = "\n\nWrite the complete original function" + template["instruction"].split(
        "\n\nWrite the complete original function", 1)[1]

    def check(index):
        item = rows[index]
        name = "extra-bigcode-" + item["task_id"].split("/")[1]
        visible = OUTPUT / "visible" / name
        visible.mkdir(parents=True, exist_ok=True)
        (visible / "TASK.txt").write_text(item["instruct_prompt"], encoding="utf-8")
        case = dict(template, task_id=item["task_id"], row_index=int(index),
                    instruction=item["instruct_prompt"] + suffix,
                    visible_dir=str(visible), private_dir=str(pool))
        passed = all(suite.reference(name, case, attempt) for attempt in (1, 2))
        print("REFERENCE", name, passed, flush=True)
        return name, case if passed else None

    keys = sorted((k for k in rows if rows[k]["task_id"] not in used),
                  key=lambda k: suite.rank(rows[k]["task_id"]))
    with ThreadPoolExecutor(3) as pool_workers:
        screened = dict(pool_workers.map(check, keys))
    write_json(OUTPUT / "fixtures.json", screened)


def panels():
    original = {n: c for n, c in suite.holdout().items() if c["benchmark"] == "bigcodebench-hard"}
    additional = {n: c for n, c in suite.read(OUTPUT / "fixtures.json").items() if c}
    return original, additional


if __name__ == "__main__":
    prepare()
