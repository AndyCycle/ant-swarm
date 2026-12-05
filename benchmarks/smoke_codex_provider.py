"""Small real-provider check, outside all benchmark task sets."""

import argparse
import json
import secrets

from .codex_deepseek import ARM, configure, launch
from .usable_agents import OUTPUT, docker, execute, write_json


def smoke(label):
    directory = OUTPUT / ARM / label
    directory.mkdir(parents=True)
    container = "antswarm-codex-provider-smoke-" + secrets.token_hex(4)
    docker("run", "-d", "--pull=never", "--network", "none", "--cpus=2", "--memory=3072m", "--name", container,
           "--entrypoint", "sleep", "antswarm-expanded:20261202", "infinity")
    case = {"instruction": "Use sandbox terminal to write the exact text deepseek-codex-native into /app/provider-proof.txt. "
                           "Read the file back to verify it. This is a tiny integration check; do it in this main session. "
                           "Then call sandbox finish and end with a concise final response."}
    try:
        home, public = configure(directory, {"container": container}, case)
        report = launch(directory, home, public, case["instruction"], wall_limit=180)
        write_json(directory / "process.json", report)
        proof = execute(container, "cat /app/provider-proof.txt")
        write_json(directory / "proof.json", proof)
        assert report["exit"] == 0 and proof["exit"] == 0 and proof["output"] == "deepseek-codex-native", report
        calls = [json.loads(s) for s in (directory / "requests.jsonl").read_text().splitlines()]
        assert all(r["status"] == 200 and r["usage"]["reasoning_tokens"] == 0 for r in calls)
        write_json(directory / "summary.json", {"passed": True, "supplier_calls": len(calls),
                   "token_usage": sum(r["usage"]["total_tokens"] for r in calls), "native_seconds": report["seconds"],
                   "benchmark_candidate": False, "proof": proof})
        print((directory / "summary.json").read_text())
    finally:
        docker("rm", "-f", container)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="setup-provider-smoke")
    smoke(parser.parse_args().label)
