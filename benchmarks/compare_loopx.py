"""Run CooperBench task 43 with a matched worker and LoopX write leases."""

import argparse
import io
import json
import os
import sys
from contextlib import redirect_stdout
from functools import partial
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from ant_swarm import CompatibleModel, run
from ant_swarm import runner
from ant_swarm.world import World

from .compare_architectures import BASE_URL, KEY_ENV, MAX_TOKENS, MODEL
from .pilot import COOPER_FILES, _code_task, _make_patch, _write_json

GOAL = "cooperbench-43"
ARMS = ("loopx-exclusive", "ant-signals", "ant-solo")


class LoopXControl:
    def __init__(self, root, targets, max_calls, *, scopes=None, workers=2,
                 goal=GOAL, domain="cooperbench", objective="Produce a combined candidate patch for CooperBench task 43.",
                 surface="cooperbench-patch", probe="exact-edit-and-ast",
                 evidence="passed exact replacement and Python syntax checks"):
        from loopx.cli import main as cli
        from loopx.control_plane.testing.canary_harness import write_fixture_registry

        started = perf_counter()
        self.cli = cli
        self.goal = goal
        self.surface = surface
        self.probe = probe
        self.evidence = evidence
        scopes = scopes if scopes is not None else {target: COOPER_FILES for target in targets}
        project_scope = sorted({path for paths in scopes.values() for path in paths})
        project = (root / "project").resolve()
        self.project = project
        self.runtime = (root / "runtime").resolve()
        self.registry = project / ".loopx" / "registry.json"
        self.trace = root / "cli.jsonl"
        self.conflicts = 0
        self.guards = 0
        self.debits = 0
        self.seconds = 0.0
        self.active = {}
        self.versions_after_release = {}
        state = project / ".codex" / "goals" / goal / "ACTIVE_GOAL_STATE.md"
        state.parent.mkdir(parents=True)
        state.write_text(
            "---\nstatus: active\nupdated_at: 2026-11-09T00:00:00+00:00\n---\n"
            "# Active Goal State\n\n## Objective\n\n"
            f"{objective}\n\n## Agent Todo\n",
            encoding="utf-8",
        )
        write_fixture_registry(project=project, runtime_root=self.runtime, registry_path=self.registry,
                               goal_id=goal, domain=domain, adapter_kind="generic_project_goal_v0",
                               state_file=str(state), quota_allowed_slots=max_calls,
                               peer_independent_worktree_required=False,
                               extra_goal_fields={"coordination": {"agent_model": "peer_v1",
                                   "registered_agents": [f"worker-{i}" for i in range(1, workers + 1)],
                                   "write_scope": project_scope}})
        operation = ("--operation-id", "benchmark-bootstrap")
        prepared = self.call("coordination-shadow", "prepare-import", *operation, "--provider", "sqlite",
                             "--target-handoff-mode", "hard_lease")["cold_import"]
        self.call("coordination-shadow", "apply-import", *operation, "--plan-sha256", prepared["plan_sha256"],
                  "--writers-stopped", "--execute")
        self.todos = {target: self.call("todo", "add", "--role", "agent", "--text", f"Implement {target}",
                                        *(item for path in scopes[target]
                                          for item in ("--required-write-scope", path)))["todo_id"]
                      for target in targets}
        self.setup_seconds = perf_counter() - started
        self.seconds = 0.0

    def call(self, *args, allowed_error=None):
        stdout = io.StringIO()
        started = perf_counter()
        with redirect_stdout(stdout):
            code = self.cli(["--registry", str(self.registry), "--runtime-root", str(self.runtime),
                             "--format", "json", *args, "--goal-id", self.goal])
        elapsed = perf_counter() - started
        self.seconds += elapsed
        result = json.loads(stdout.getvalue())
        with self.trace.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"command": args, "exit": code, "seconds": round(elapsed, 4),
                                  "result": result}, ensure_ascii=False) + "\n")
        if (code or result.get("ok") is False) and (not allowed_error or result.get("error_code") != allowed_error):
            raise RuntimeError(f"LoopX {' '.join(args[:2])} failed: "
                               f"{result.get('error') or result.get('reason') or result.get('error_code')}")
        return result

    def release(self, target):
        agent, turn, version = self.active.pop(target)
        result = self.call("task-lease", "release", "--todo-id", self.todos[target],
                           "--owner", agent, "--idempotency-key", turn, "--expected-version", version)
        self.versions_after_release[target] = result["lease"]["version"]


class LeasedWorld(World):
    def __init__(self, db, task, *, control, **world_options):
        super().__init__(db, task, **world_options)
        self.control = control
        self.owners = {}
        self.denied_round = {}

    def claim(self, worker, eligible, round_number):
        agent = f"worker-{worker}"
        target = next((target for target in self.pending() if target in eligible
                       and self.denied_round.get(target) != round_number
                       and self.owners.get(target, agent) == agent), None)
        if target is None:
            return None
        todo = ("--todo-id", self.control.todos[target])
        if target in self.control.active:
            _, turn, _ = self.control.active[target]
        else:
            turn = f"round-{round_number}-{agent}-{target}"
            result = self.control.call("todo", "claim", *todo, "--claimed-by", agent, "--agent-id", agent,
                                       "--claim-operation-id", f"claim-{turn}",
                                       "--task-lease-idempotency-key", turn, "--task-lease-expected-version",
                                       str(self.control.versions_after_release.get(target, 0)),
                                       allowed_error="write_scope_conflict")
            if result.get("error_code") == "write_scope_conflict":
                self.control.conflicts += 1
                self.denied_round[target] = round_number
                self.record("loopx_lease_conflict", round=round_number, worker=worker, target=target)
                return None
            self.owners[target] = agent
            self.control.active[target] = (agent, turn, str(result["lease"]["version"]))
        guard = self.control.call("quota", "should-run", *todo, "--agent-id", agent,
                                  "--runtime-profile", "generic_cli", "--turn-instance-id", turn)
        self.control.guards += 1
        if not guard.get("should_run"):
            self.control.release(target)
            self.record("loopx_guard_deferred", round=round_number, worker=worker, target=target,
                        state=guard.get("state"))
            return None
        job = super().claim(worker, frozenset({target}), round_number)
        if job is None:
            self.control.release(target)
            raise RuntimeError(f"LoopX authorized {target} but it is unavailable in the artifact store")
        return job

    def finish(self, job, round_number, content, error):
        outcome = super().finish(job, round_number, content, error)
        target = job.target
        if outcome != "committed" or target in self.pending():
            # Keep retries inside the admitted Turn until it can settle or the request budget ends.
            return outcome

        agent, turn, version = self.control.active.pop(target)
        todo = ("--todo-id", self.control.todos[target], "--agent-id", agent, "--turn-instance-id", turn)
        self.control.call("todo", "complete", *todo, "--claimed-by", agent,
                          "--task-lease-idempotency-key", turn, "--task-lease-expected-version", version,
                          "--evidence", f"{target} {self.control.evidence}")
        self.control.call("refresh-state", *todo, "--agent-lane", agent, "--progress-scope", "agent_lane",
                          "--delivery-workspace-path", str(self.control.project),
                          "--classification", "validated_progress", "--delivery-batch-scale", "multi_surface",
                          "--delivery-outcome", "outcome_progress", "--delivery-boundary", "in_flight_continuation",
                          "--progress-result-class", "advanced", "--progress-surface-id", self.control.surface,
                          "--progress-work-item-id", self.control.todos[target], "--progress-hypothesis-id", target,
                          "--progress-probe-kind", self.control.probe, "--progress-coverage-scope-id", target,
                          "--progress-evidence-id", f"artifact:{target}", "--no-global-sync")
        spent = self.control.call("quota", "spend-slot", *todo, "--slots", "1", "--source", "heartbeat", "--execute")
        if not spent.get("appended"):
            raise RuntimeError(f"LoopX did not record the validated {target} turn")
        self.control.debits += 1
        return outcome


def _run_loopx(task, model, directory, control_root, max_calls):
    control = LoopXControl(control_root, task.editable, max_calls)
    with patch.object(runner, "World", partial(LeasedWorld, control=control)):
        summary = run(task, model, directory, workers=2, max_calls=max_calls)
    for target in tuple(control.active):
        control.release(target)
    summary.update(loopx_lease_conflicts=control.conflicts, loopx_quota_checks=control.guards,
                   loopx_slots_spent=control.debits, loopx_cli_seconds=round(control.seconds, 4),
                   loopx_setup_seconds=round(control.setup_seconds, 4))
    _write_json(directory / "summary.json", summary)
    return summary


def _generate(args, model):
    files = {name: (args.inputs / "cooper-source" / name).read_text(encoding="utf-8") for name in COOPER_FILES}
    specs = {f"feature{i}": (args.inputs / f"cooper-feature{i}.md").read_text(encoding="utf-8") for i in (2, 3)}
    task = _code_task(files, specs)
    args.out.mkdir(parents=True)
    arms = (args.arm,) if args.arm else ARMS
    for trial in range(args.trials):
        group = args.out / f"trial-{trial + 1:02}"
        group.mkdir()
        offset = trial % len(arms)
        for arm in arms[offset:] + arms[:offset]:
            directory = group / arm
            if arm == "loopx-exclusive":
                report = _run_loopx(task, model, directory, group / "loopx-control", args.max_calls)
            else:
                report = run(task, model, directory, workers=2 if arm == "ant-signals" else 1,
                             max_calls=args.max_calls)
            if report["status"] == "passed":
                candidate = _make_patch(files, task.editable, directory)
                (directory / "candidate.patch").write_bytes(candidate.encode("utf-8"))
            print(group.name, arm, report["status"], "calls", report["calls"], "stale", report["stale"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=Path("runs/bench-inputs"))
    parser.add_argument("--loopx-source", type=Path, default=Path("runs/bench-inputs/loopx"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--max-calls", type=int, default=6)
    parser.add_argument("--arm", choices=ARMS, help="Run only one arm for an isolated rerun")
    args = parser.parse_args()
    if min(args.trials, args.max_calls) < 1:
        parser.error("trials and max-calls must be positive")
    if not os.environ.get(KEY_ENV):
        parser.error(f"set {KEY_ENV} in the process environment")
    sys.path.insert(0, str(args.loopx_source.resolve()))
    model = CompatibleModel(BASE_URL, MODEL, api_key=os.environ[KEY_ENV], max_tokens=MAX_TOKENS, no_thinking=True)
    with patch.dict(os.environ, {"LOOPX_CONTEXT_DELIVERY": "off", "LOOPX_USAGE_PING": "0"}):
        _generate(args, model)


if __name__ == "__main__":
    main()
