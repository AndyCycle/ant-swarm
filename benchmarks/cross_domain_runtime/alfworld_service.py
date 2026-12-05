"""Hold native ALFWorld state outside the candidate container."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import textworld
import textworld.gym
from alfworld.agents.environment.alfred_tw_env import AlfredDemangler

ORACLE = os.environ.get("ORACLE") == "1"
ADMIN = os.environ["EVAL_ADMIN_TOKEN"]
SHOW_ACTION_MENU = os.environ.get("SHOW_ACTION_MENU", "1") == "1"
wrappers = [AlfredDemangler(shuffle=False)]
infos = textworld.EnvInfos(won=True, admissible_commands=True, score=True, max_score=True,
                           extras=[])
identifier = textworld.gym.register_game("/games/game.tw-pddl", infos,
                                        max_episode_steps=50, wrappers=wrappers)
env = textworld.gym.make(identifier)
env.seed(42)
observation, info = env.reset()
score, done, steps = 0, False, 0
trace = []
lock = threading.Lock()


def visible():
    result = {"observation": observation, "done": bool(done), "steps": steps, "step_limit": 50}
    if SHOW_ACTION_MENU:
        result["admissible_commands"] = info["admissible_commands"]
    return result


def act(command):
    global observation, info, score, done, steps
    if done:
        return visible()
    before = list(info["admissible_commands"])
    admissible = command in before
    observation, score, done, info = env.step(command)
    steps += 1
    trace.append({"step": steps, "command": command, "in_admissible_list": admissible,
                  "native_admissible_before": before, **visible(), "won": bool(info["won"])})
    return visible()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send_json(self, value):
        body = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        with lock:
            if self.path == "/observe":
                self.send_json(visible())
            elif self.path == f"/admin/{ADMIN}":
                self.send_json({"won": bool(info["won"]), "done": bool(done), "score": score,
                                "max_score": info["max_score"], "steps": steps, "trace": trace,
                                "oracle": ORACLE})
            else:
                self.send_error(404)

    def do_POST(self):
        with lock:
            if self.path == "/step":
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not isinstance(data.get("command"), str):
                    self.send_error(400)
                    return
                self.send_json(act(data["command"]))
            elif self.path == f"/oracle/{ADMIN}" and ORACLE:
                for command in json.load(open("/games/game.tw-pddl"))["walkthrough"]:
                    act(command)
                self.send_json({"won": bool(info["won"]), "steps": steps})
            else:
                self.send_error(404)


print("ALFWorld service ready", flush=True)
ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
