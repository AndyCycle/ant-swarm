"""Download the public inputs used by the benchmark pilots."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from .pilot import BFCL_CATEGORIES, COOPER_FILES, COOPER_REPO, SWE_FILE, SWE_INSTANCE, _write_json

BFCL = "https://raw.githubusercontent.com/ShishirPatil/gorilla/f7cf735/berkeley-function-call-leaderboard/bfcl_eval/data"
COOPER = f"https://raw.githubusercontent.com/cooperbench/CooperBench/v0.0.29/dataset/{COOPER_REPO}/task43"
DIRTY_EQUALS = "https://raw.githubusercontent.com/samuelcolvin/dirty-equals/593bcccf738ab8b724d7cb860881d74344171f5f"
SWE_ROWS = "https://datasets-server.huggingface.co/rows?" + urlencode({
    "dataset": "SWE-bench/SWE-bench_Verified", "config": "default", "split": "test", "offset": 0, "length": 1,
})


def _download(item):
    path, url = item
    with urlopen(url, timeout=60) as response:
        data = response.read()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("runs/bench-inputs"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    files = {}
    for category in BFCL_CATEGORIES:
        name = f"BFCL_v4_{category}.json"
        files[args.out / name] = f"{BFCL}/{name}"
        files[args.out / f"answer-{name}"] = f"{BFCL}/possible_answer/{name}"
    for name in COOPER_FILES:
        files[args.out / "cooper-source" / name] = f"{DIRTY_EQUALS}/{name}"
    for number in (2, 3):
        feature = f"feature{number}"
        files[args.out / f"cooper-{feature}.md"] = f"{COOPER}/{feature}/feature.md"
        test = args.out / "cooper-grade" / COOPER_REPO / "task43" / feature / "tests.patch"
        files[test] = f"{COOPER}/{feature}/tests.patch"

    with urlopen(SWE_ROWS, timeout=60) as response:
        case = json.load(response)["rows"][0]["row"]
    if case["instance_id"] != SWE_INSTANCE:
        raise ValueError(f"Expected the Verified dataset to start with {SWE_INSTANCE}.")
    _write_json(args.out / "swe-verified-grade.json", [case])
    _write_json(args.out / "swe-verified-issue.json", {
        key: case[key] for key in ("instance_id", "repo", "base_commit", "problem_statement")
    })
    files[args.out / "astropy-separable.py"] = (
        f"https://raw.githubusercontent.com/{case['repo']}/{case['base_commit']}/{SWE_FILE}"
    )
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(_download, files.items()))
    print(f"Prepared inputs in {args.out.resolve()}")


if __name__ == "__main__":
    main()
