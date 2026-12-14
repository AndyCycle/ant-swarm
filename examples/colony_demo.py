"""Offline same-task collaboration on a leaderboard schema migration."""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from ant_swarm import Reply, run_colony


class LeaderboardEnvironment:
    def __init__(self):
        self.artifacts = {
            "schema": {"score_field": "score"},
            "api": {"field": "score"},
            "docs": {"field": "score"},
            "leaderboard": {"field": "score", "direction": "descending"},
        }

    def execute(self, command):
        if command == "migrate":
            self.artifacts["schema"]["score_field"] = "points"
        else:
            target = {"repair_api": "api", "repair_docs": "docs", "repair_leaderboard": "leaderboard"}[command]
            self.artifacts[target]["field"] = self.artifacts["schema"]["score_field"]
        return {"exit": 0, "output": json.dumps(self.artifacts)}

    def check(self):
        field = self.artifacts["schema"]["score_field"]
        return [dict(name=target + "-field", status="pass" if self.artifacts[target]["field"] == field else "fail",
                     output=f"{target} must use current score field {field!r}; observed {self.artifacts[target]['field']!r}")
                for target in ("api", "docs", "leaderboard")]


class MockColonyModel:
    """Read each new claim. Only the legacy demo spends a call writing a report."""

    def __init__(self):
        self.calls = 0

    def generate(self, messages, **kwargs):
        self.calls += 1
        reports = any(t["function"]["name"] == "publish_evidence" for t in kwargs["tools"])
        last = messages[-1]
        if last["role"] == "tool" and reports:
            result = json.loads(last["content"])
            name = "publish_evidence"
            args = {"summary": "The shared environment has changed; inspect its current public checks.",
                    "evidence_ids": [result["evidence_id"]]}
        elif last["role"] == "tool":
            artifacts = json.loads(json.loads(last["content"])["output"])
            target = next((k for k in ("api", "docs", "leaderboard")
                           if artifacts[k]["field"] != artifacts["schema"]["score_field"]), None)
            name, args = ("terminal", {"command": "repair_" + target}) if target else ("finish", {})
        else:
            request = json.loads(last["content"].partition("\n")[0])
            signal = request["claimed_work"]["signal"]
            if not request["claimed_work"]["revision"]:
                name, args = "terminal", {"command": "migrate"}
            elif signal.startswith("check:"):
                target = signal.removeprefix("check:").removesuffix("-field")
                name, args = "terminal", {"command": "repair_" + target}
            else:
                name = "finish"
                args = {"summary": "All three consumers match the current schema."} if reports else {}
        return Reply("", model="offline-mock", tool_calls=[{
            "id": f"mock-{self.calls}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=3)
    parser.add_argument("--coordination", choices=("legacy", "traces", "adaptive"), default="traces")
    parser.add_argument("--pack-evidence", action="store_true", help="Prioritize complete recent observations")
    parser.add_argument("--evidence-format", choices=("json", "records"), default="json")
    args = parser.parse_args()
    if args.coordination == "legacy" and (args.pack_evidence or args.evidence_format == "records"):
        parser.error("Evidence layout options require --coordination traces or adaptive")
    output = args.out or Path("runs") / ("colony-demo-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ"))
    environment = LeaderboardEnvironment()
    result = run_colony("Migrate the score field to points and update the API, documentation and leaderboard.",
                        MockColonyModel(), environment.execute, environment.check, output,
                        workers=args.workers, max_calls=36, quantum=4 if args.coordination == "legacy" else 1,
                        coordination=args.coordination, pack_evidence=args.pack_evidence, evidence_format=args.evidence_format)
    print(json.dumps({"result": result, "artifacts": environment.artifacts, "logs": str(output.resolve())}, indent=2))
    correct = (environment.artifacts["schema"]["score_field"] == "points"
               and all(c["status"] == "pass" for c in environment.check()))
    return 0 if result["status"] == "candidate_delivered" and correct else 1


if __name__ == "__main__":
    raise SystemExit(main())
