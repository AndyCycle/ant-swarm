"""LoopX-native Todo admission/leases/settlement with the shared terminal executor."""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from time import perf_counter
from unittest.mock import patch

from .compare_loopx import LoopXControl
from .matched_executor import episode
from .usable_agents import OUTPUT, ROOT, write_json


class MatchedControl(LoopXControl):
    """Same native authority initialization, using the public console entrypoint."""

    def __init__(self, root, targets, max_calls, *, scopes, workers, goal, domain, objective, surface, probe, evidence):
        started = perf_counter()
        from loopx.entrypoint import main
        from loopx.control_plane.testing.canary_harness import write_fixture_registry

        self.cli, self.goal, self.surface, self.probe, self.evidence = main, goal, surface, probe, evidence
        self.project = (root / "project").resolve()
        self.runtime = (root / "runtime").resolve()
        self.registry = self.project / ".loopx/registry.json"
        self.trace = root / "cli.jsonl"
        self.conflicts = self.guards = self.debits = 0
        self.seconds = 0.0
        self.active, self.versions_after_release = {}, {}
        state = self.project / ".codex/goals" / goal / "ACTIVE_GOAL_STATE.md"
        state.parent.mkdir(parents=True)
        state.write_text("---\nstatus: active\nupdated_at: " + datetime.now(UTC).isoformat() +
                         "\n---\n# Active Goal State\n\n## Objective\n" + objective + "\n\n## Agent Todo\n", encoding="utf-8")
        write_fixture_registry(project=self.project, runtime_root=self.runtime, registry_path=self.registry,
            goal_id=goal, domain=domain, adapter_kind="generic_project_goal_v0", state_file=str(state),
            quota_allowed_slots=max_calls, peer_independent_worktree_required=False,
            extra_goal_fields={"coordination": {"agent_model": "peer_v1",
                "registered_agents": [f"worker-{i}" for i in range(1, workers + 1)],
                "write_scope": sorted({path for paths in scopes.values() for path in paths})}})
        operation = ("--operation-id", "benchmark-bootstrap")
        prepared = self.call("coordination-shadow", "prepare-import", *operation, "--provider", "sqlite",
                             "--target-handoff-mode", "hard_lease")["cold_import"]
        self.call("coordination-shadow", "apply-import", *operation, "--plan-sha256", prepared["plan_sha256"],
                  "--writers-stopped", "--execute")
        self.todos = {target: self.call("todo", "add", "--role", "agent", "--text", f"Implement {target}",
                      *(item for path in scopes[target] for item in ("--required-write-scope", path)))["todo_id"]
                      for target in targets}
        self.setup_seconds = perf_counter() - started
        self.seconds = 0.0


def claim(control, name, worker, turn):
    todo = control.todos[name]
    response = control.call("todo", "claim", "--todo-id", todo, "--claimed-by", worker,
                            "--agent-id", worker, "--claim-operation-id", "claim-" + turn,
                            "--task-lease-idempotency-key", turn, "--task-lease-expected-version", "0")
    version = str(response["lease"]["version"])
    control.active[name] = (worker, turn, version)
    gate = control.call("quota", "should-run", "--todo-id", todo, "--agent-id", worker,
                        "--runtime-profile", "generic_cli", "--turn-instance-id", turn)
    control.guards += 1
    if not gate["should_run"]:
        raise RuntimeError(f"LoopX admission denied {name}: {gate}")


def settle(control, name, report):
    worker, turn, version = control.active[name]
    destination = control.project / "tasks" / name / "episode.json"
    write_json(destination, report)
    todo = ("--todo-id", control.todos[name], "--agent-id", worker, "--turn-instance-id", turn)
    control.call("todo", "complete", *todo, "--claimed-by", worker,
                 "--task-lease-idempotency-key", turn, "--task-lease-expected-version", version,
                 "--evidence", "Candidate episode recorded; hidden behavioral score is evaluated separately.")
    control.call("refresh-state", *todo, "--agent-lane", worker, "--progress-scope", "agent_lane",
                 "--delivery-workspace-path", str(control.project), "--classification", "validated_progress",
                 "--delivery-batch-scale", "multi_surface", "--delivery-outcome", "outcome_progress",
                 "--delivery-boundary", "in_flight_continuation", "--progress-result-class", "advanced",
                 "--progress-surface-id", control.surface, "--progress-work-item-id", control.todos[name],
                 "--progress-hypothesis-id", name, "--progress-probe-kind", control.probe,
                 "--progress-coverage-scope-id", name, "--progress-evidence-id", "episode:" + name,
                 "--no-global-sync")
    spent = control.call("quota", "spend-slot", *todo, "--slots", "1", "--source", "heartbeat", "--execute")
    assert spent["appended"]
    control.debits += 1
    del control.active[name]


def run(names, *, suite, label="matched", worker_function=episode):
    names = sorted(names)
    sys.path.insert(0, str(ROOT / "runs/bench-inputs/loopx"))
    started = perf_counter()
    with patch.dict(os.environ, {"LOOPX_CONTEXT_DELIVERY": "off", "LOOPX_USAGE_PING": "0"}):
        control = MatchedControl(OUTPUT / f"loopx-control-{label}", names, len(names), workers=3,
            scopes={name: [f"tasks/{name}/episode.json"] for name in names}, goal=f"benchmark-{label}",
            domain="matched-public-benchmark", objective="Produce one candidate episode per public task.",
            surface="candidate-episodes", probe="episode-recorded",
            evidence="candidate episode recorded without access to hidden grading")
        try:
            with ThreadPoolExecutor(3) as pool:
                for batch in range(0, len(names), 3):
                    admitted = []
                    for index, name in enumerate(names[batch:batch + 3], 1):
                        worker, turn = f"worker-{index}", f"batch-{batch // 3 + 1}-worker-{index}-{name}"
                        claim(control, name, worker, turn)
                        admitted.append(name)
                    attempts = [(name, pool.submit(worker_function, "loopx-matched", name, suite=suite))
                                for name in admitted]
                    for name, future in attempts:
                        report = json.loads(future.result().text)["content"]
                        settle(control, name, report)
        finally:
            for name in tuple(control.active):
                control.release(name)
        report = {"architecture": "loopx-matched", "executor": "matched-terminal-v1", "workers": 3,
                  "tasks": len(names), "loopx_setup_seconds": round(control.setup_seconds, 4),
                  "loopx_cli_seconds": round(control.seconds, 4), "quota_checks": control.guards,
                  "slots_spent": control.debits, "campaign_wall_seconds": round(perf_counter() - started, 4)}
        write_json(OUTPUT / f"loopx-control-{label}" / "summary.json", report)
        return report
