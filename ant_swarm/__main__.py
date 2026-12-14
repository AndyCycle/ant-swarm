import argparse
import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from .leaderboard import FakeModel, leaderboard_task
from .models import CompatibleModel
from .runner import run
from .world import read_events


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the ant-swarm leaderboard experiment.")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "compare"):
        mode = commands.add_parser(command, help="Run one strategy" if command == "run" else "Run both strategies")
        if command == "run":
            mode.add_argument("--strategy", choices=("fixed", "signals", "ready", "demand"), default="signals")
        mode.add_argument("--workers", type=int, default=3)
        mode.add_argument("--max-calls", type=int, default=12, help="Model call budget per run")
        mode.add_argument("--out", type=Path, help="New run directory (default: under runs/)")
        mode.add_argument("--backend", choices=("fake", "compatible"), default="fake")
        mode.add_argument("--base-url", help="Provider base URL, before /chat/completions")
        mode.add_argument("--model", help="Provider's model ID")
        mode.add_argument("--key-env", default="SWARM_API_KEY", help="Environment variable holding the API key")
        mode.add_argument("--max-tokens", type=int, default=192, help="Output token limit per request")
        mode.add_argument("--timeout", type=float, default=45, help="HTTP socket timeout in seconds")
        mode.add_argument("--no-thinking", action="store_true", help="Send DeepSeek's thinking=disabled option")

    logs = commands.add_parser("logs", help="Print stored events as JSON Lines")
    logs.add_argument("run_dir", type=Path, help="Run directory containing world.sqlite3 or colony.sqlite3")
    logs.add_argument("--event", help="Filter by exact event name")
    return parser


def main() -> int:
    parser = _arguments()
    args = parser.parse_args()
    if args.command == "logs":
        if (args.run_dir / "colony.sqlite3").exists():
            with (args.run_dir / "events.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    event = json.loads(line)
                    if not args.event or event["event"] == args.event:
                        print(json.dumps(event, ensure_ascii=True))
            return 0
        try:
            for event in read_events(args.run_dir / "world.sqlite3", args.event):
                print(json.dumps(event, ensure_ascii=True))
        except sqlite3.Error as exc:
            parser.error(f"could not read run database: {exc}")
        return 0

    if min(args.workers, args.max_calls, args.max_tokens, args.timeout) <= 0:
        parser.error("workers, max-calls, max-tokens and timeout must be positive")
    if args.backend == "compatible":
        if not (args.base_url and args.model):
            parser.error("--backend compatible requires --base-url and --model")
        model = CompatibleModel(args.base_url, args.model, api_key=os.getenv(args.key_env),
                                max_tokens=args.max_tokens, timeout=args.timeout,
                                no_thinking=args.no_thinking)
    else:
        model = FakeModel()

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    output = args.out or Path("runs") / f"{args.command}-{stamp}"
    task = leaderboard_task()
    try:
        if args.command == "run":
            summary = run(task, model, output, strategy=args.strategy,
                          workers=args.workers, max_calls=args.max_calls)
            print(json.dumps(summary, indent=2))
            passed = summary["status"] == "passed"
        else:
            output.mkdir(parents=True)
            summaries = [
                run(task, model, output / strategy, strategy=strategy,
                    workers=args.workers, max_calls=args.max_calls)
                for strategy in ("fixed", "signals")
            ]
            (output / "comparison.json").write_text(json.dumps(summaries, indent=2) + "\n", encoding="utf-8")
            print(f"{'strategy':<10} {'status':<22} {'calls':>5} {'stale':>5} {'recovery rounds':>16} {'width':>6}")
            for summary in summaries:
                print(f"{summary['strategy']:<10} {summary['status']:<22} {summary['calls']:>5} "
                      f"{summary['stale']:>5} {str(summary['recovery_rounds']):>16} "
                      f"{str(summary['recovery_width']):>6}")
            passed = all(summary["status"] == "passed" for summary in summaries)
    except FileExistsError:
        parser.error(f"output directory already exists: {output}")

    print(f"Run files: {output.resolve()}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
