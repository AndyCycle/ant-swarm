"""Original state transitions with a public bridge and authenticated snapshot."""

import json
import os
import shutil
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Environment:
    def __init__(self, config):
        self.config, self.steps, self.trace = config, 0, []
        self.kind = config["kind"]
        if self.kind == "scienceworld":
            from scienceworld import ScienceWorldEnv
            self.world = ScienceWorldEnv(envStepLimit=200)
            self.world.load(config["task_name"], config["variation"], "", generateGoldPath=False)
            observation, info = self.world.reset()
            self.current = self.science_view(observation, info, False)
        else:
            from appworld import AppWorld, update_root
            shutil.copytree("/public-source/data", "/appworld-root/data")
            assert not list(Path("/appworld-root/data").rglob("ground_truth"))
            update_root("/appworld-root")
            self.world = AppWorld(task_id=config["task_id"], experiment_name="candidate", load_ground_truth=False,
                                  raise_on_failure=False)
            self.current = self.app_view("Ready. Execute Python code using the persistent apis and requester objects.")

    def science_view(self, observation, info, done):
        return {"observation": observation, "look": info["look"], "inventory": info["inv"],
                "task": info["taskDesc"], "moves": info["moves"], "score": info["score"],
                "done": bool(done) or self.steps >= 200, "steps": self.steps, "step_limit": 200}

    def app_view(self, output):
        return {"observation": output, "task": self.world.task.instruction,
                "supervisor": dict(self.world.task.supervisor), "datetime": self.world.task.datetime.isoformat(),
                "apps": dict(self.world.task.app_descriptions), "native_interactions": self.world.num_interactions,
                "done": self.world.task_completed() or self.steps >= 200, "steps": self.steps, "step_limit": 200}

    def step(self, command):
        if self.current["done"]:
            return self.current
        self.steps += 1
        if self.kind == "scienceworld":
            # Keep the complete upstream wrapper call, including valid-action enumeration.
            # Only the returned public JSON is filtered; observe returns this cache unchanged.
            observation, _, done, info = self.world.step(command)
            self.current = self.science_view(observation, info, done)
        else:
            output = self.world.execute(command)
            self.current = self.app_view(output)
        self.trace.append({"command": command, **self.current})
        return self.current

    def snapshot(self):
        result = {"kind": self.kind, "steps": self.steps, "public": self.current, "trace": self.trace}
        if self.kind == "scienceworld":
            raw = float(self.world.server.getScore())
            completed = bool(self.world.server.getCompleted())
            result.update(raw_score=raw, native_completed=completed, won=raw == 1.0 and completed,
                          score=max(0, int(round(100 * raw))), moves=self.world.get_num_moves())
        else:
            self.world._save_state(self.world.output_db_home_path_on_disk)
            self.world.save_logs()
            result.update(output_directory=self.world.output_directory,
                          output_dbs=self.world.output_db_home_path_on_disk)
        return result


CONFIG = json.loads(os.environ["FURTHER_TASK_CONFIG"])
ENV = Environment(CONFIG)
TOKEN = os.environ["EVAL_ADMIN_TOKEN"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def respond(self, value):
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/observe":
            self.respond(ENV.current)
        elif self.path == "/admin/" + TOKEN:
            self.respond(ENV.snapshot())
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/step":
            self.send_error(404)
            return
        command = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["command"]
        self.respond(ENV.step(command))


# AppWorld's upstream SIGALRM execution timeout requires the process main thread.
HTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
