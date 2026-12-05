"""The same Docker execute() used by Ant/LoopX, exposed to native Codex via MCP."""

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from time import perf_counter

from mcp.server.fastmcp import FastMCP

from .usable_agents import execute


def serve(config_path):
    config = json.loads(config_path.read_text(encoding="utf-8"))
    directory = Path(config["directory"])
    log_path = directory / f"mcp-terminal-{os.getpid()}.jsonl"
    lock = Lock()
    server = FastMCP("sandbox")

    def record(row):
        with lock, log_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

    @server.tool(description="Run a Linux terminal command in the task sandbox, initially in /app. Inspect inputs, edit code and verify work here.")
    def terminal(command: str) -> dict:
        started = perf_counter()
        requested = datetime.now(UTC).isoformat()
        result = execute(config["container"], command, timeout=config["terminal_timeout"])
        record({"event": "terminal", "requested_at_utc": requested, "completed_at_utc": datetime.now(UTC).isoformat(),
                "seconds": round(perf_counter() - started, 4), "command": command, "result": result})
        return {**result, "output": result["output"][:10000]}

    @server.tool(description="Record that the sandbox task candidate is ready for independent evaluation.")
    def finish() -> dict:
        record({"event": "finish", "utc": datetime.now(UTC).isoformat()})
        return {"output": "Candidate recorded. The main Codex agent may now provide its final response."}

    server.run(transport="stdio")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    serve(parser.parse_args().config)
