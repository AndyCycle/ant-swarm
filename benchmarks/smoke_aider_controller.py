"""Offline integration check: genuine native roles, fake completions, toy sandbox."""

import hashlib
import json
import os
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from .usable_agents import OUTPUT, docker, execute, write_json


def main():
    from aider.models import Model
    from litellm import ModelResponse
    from .aider_controller import child

    directory = (OUTPUT / "setup-validation/aider-native-smoke").resolve()
    workspace = directory / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "controller.py").write_text("# Stub target\n")
    (workspace / "environment.json").write_text("{}")
    (workspace / "environment.py").write_text("from pathlib import Path\nprint(Path('/tmp/aider-toy.json').read_text())\n")
    subprocess.run(["git", "init", str(workspace)], capture_output=True, check=True)
    container = "antswarm-aider-smoke-" + secrets.token_hex(4)
    docker("run", "-d", "--label", "org.antswarm.eval=further-smoke", "--network", "none", "--name", container,
           "--entrypoint", "sleep", "antswarm-expanded:20261202", "infinity")
    sends = []

    class Budget(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            body = json.dumps({"used": len(sends), "limit": 36}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def fake_send(self, messages, functions, stream, temperature):
        index = len(sends)
        assert index < 4, "Unexpected extra native request in offline fixture"
        if index % 2 == 0:
            text = "Edit controller.py to advance the toy JSON step once and print its actual new contents."
        else:
            code = ("import json\nfrom pathlib import Path\np=Path('/tmp/aider-toy.json')\n"
                    "state=json.loads(p.read_text())\nstate['steps']+=1\nstate['done']=state['steps']>=2\n"
                    "p.write_text(json.dumps(state))\nprint(p.read_text())\n" + f"print('segment{index}')\n")
            text = "controller.py\n```python\n" + code + "```\n"
        sends.append({"index": index, "messages": len(messages)})
        response = ModelResponse(model="openai/deepseek-flash", choices=[{"index": 0,
            "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2})
        return hashlib.sha1(text.encode()), response

    server = ThreadingHTTPServer(("127.0.0.1", 8769), Budget)
    Thread(target=server.serve_forever, daemon=True).start()
    original = Model.send_completion
    Model.send_completion = fake_send
    try:
        docker("cp", str(workspace) + "/.", container + ":/app")
        execute(container, "printf '%s' '{\"done\":false,\"steps\":0}' > /tmp/aider-toy.json")
        config = {"case": "toy-only", "container": container, "directory": str(directory),
                  "workspace": str(workspace), "instruction": "Advance the toy counter to2.",
                  "read_files": [], "fixture_setup_seconds": 0, "terminal_timeout": 60}
        write_json(directory / "config.json", config)
        child(directory / "config.json")
        report = json.loads((directory / "episode.json").read_text())
        events = [json.loads(x) for x in (directory / "native-coder-events.jsonl").read_text().splitlines()]
        formats = [x["edit_format"] for x in events]
        assert formats == ["architect", "editor-whole", "architect", "editor-whole"], formats
        assert events[0]["coder_identity"] == events[2]["coder_identity"]
        assert report["coder_runs"] == 2 and report["status"] == "environment_ended"
        assert report["model_send_attempts"] == len(sends) == 4
        write_json(directory / "smoke-summary.json", {"genuine_native_role_sequence": formats,
            "persistent_architect": True, "actual_docker_execution": True, "provider_requests": 0,
            "fake_boundary_only": True, "not_benchmark_performance": True, "sends": sends})
        print("OFFLINE NATIVE AIDER CONTROLLER CHECK PASSED", flush=True)
    finally:
        Model.send_completion = original
        server.shutdown()
        docker("rm", "-f", container)


if __name__ == "__main__":
    main()
