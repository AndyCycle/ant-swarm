"""Run a real tool-calling model against an existing Docker task container."""

import argparse
import json
import os
import subprocess
from pathlib import Path

from ant_swarm import CompatibleModel, run_colony


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", required=True)
    parser.add_argument("--instruction", type=Path, required=True)
    parser.add_argument("--check", action="append", required=True, help="Repeatable public check command; can be repeated")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base-url", default="https://api.deepseek.com")
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--key-env", default="DEEPSEEK_API_KEY")
    parser.add_argument("--no-thinking", action="store_true", help="DeepSeek-specific thinking.type=disabled")
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--coordination", choices=("legacy", "traces", "adaptive"), default="legacy")
    parser.add_argument("--pack-evidence", action="store_true", help="Prioritize complete recent observations in traces or adaptive mode")
    parser.add_argument("--evidence-format", choices=("json", "records"), default="json")
    parser.add_argument("--max-calls", type=int, default=36)
    args = parser.parse_args()
    if args.coordination == "legacy" and (args.pack_evidence or args.evidence_format == "records"):
        parser.error("Evidence layout options require --coordination traces or adaptive")
    key = os.environ.get(args.key_env)
    if not key:
        parser.error(f"Set {args.key_env} in the current process environment")

    def execute(command):
        result = subprocess.run([
            "docker", "exec", "-w", "/app", args.container,
            "timeout", "--kill-after=3", "120", "bash", "-lc", command,
        ], capture_output=True, timeout=140)
        return {"exit": result.returncode, "output": (result.stdout + result.stderr).decode("utf-8", "replace")}

    def check():
        records = []
        for index, command in enumerate(args.check, 1):
            result = execute(command)
            records.append(dict(name=f"user-check-{index}", command=command,
                                status="pass" if result["exit"] == 0 else "fail", **result))
        return records

    model = CompatibleModel(args.base_url, args.model, api_key=key, max_tokens=3072,
                            timeout=100, no_thinking=args.no_thinking)
    result = run_colony(args.instruction.read_text(encoding="utf-8"), model, execute, check,
                        args.out, workers=args.workers, max_calls=args.max_calls, coordination=args.coordination,
                        pack_evidence=args.pack_evidence, evidence_format=args.evidence_format)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "candidate_delivered" else 1


if __name__ == "__main__":
    raise SystemExit(main())
