"""Zero-provider-call integration check of real Codex, SSE, MCP and Docker."""

import argparse
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from .codex_deepseek import configure, launch
from .usable_agents import OUTPUT, docker, execute, write_json


def smoke(label):
    directory = OUTPUT / "setup-validation" / label
    directory.mkdir(parents=True)
    container = "antswarm-codex-smoke-" + secrets.token_hex(4)
    docker("run", "-d", "--pull=never", "--network", "none", "--cpus=2", "--memory=3072m",
           "--name", container, "--entrypoint", "sleep", "antswarm-expanded:20261202", "infinity")
    requests = []

    class Mock(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            write_json(directory / f"mock-request-{len(requests)}.json", payload)
            tools = payload["tools"]
            if len(requests) == 1:
                assert any(t["type"] == "tool_search" for t in tools)
                item = {"type": "tool_search_call", "id": "tsc_mock", "call_id": "call_search",
                        "execution": "client", "status": "completed", "arguments": {"query": "sandbox terminal", "limit": 2}}
            elif len(requests) == 2:
                loaded = [t for row in payload["input"] if row["type"] == "tool_search_output" for t in row["tools"]]
                namespace = next(t for t in loaded if t["name"] == "mcp__sandbox")
                assert any(t["name"] == "terminal" for t in namespace["tools"])
                item = {"type": "function_call", "id": "fc_mock1", "call_id": "call_mock1", "name": "terminal", "namespace": "mcp__sandbox",
                        "arguments": json.dumps({"command": "printf native-codex-proof > /app/native-proof.txt"})}
            else:
                item = {"type": "message", "id": "msg_mock2", "role": "assistant", "status": "completed",
                        "phase": "final_answer", "content": [{"type": "output_text", "text": "Done.", "annotations": []}]}
            response = {"id": f"resp_mock{len(requests)}", "object": "response", "created_at": int(time.time()),
                        "status": "completed", "model": "deepseek-flash", "output": [item], "error": None,
                        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                                  "input_tokens_details": {"cached_tokens": 0},
                                  "output_tokens_details": {"reasoning_tokens": 0}}}
            events = [
                {"type": "response.created", "response": {**response, "status": "in_progress", "output": [], "usage": None}},
                {"type": "response.output_item.added", "output_index": 0, "item": item},
                {"type": "response.output_item.done", "output_index": 0, "item": item},
                {"type": "response.completed", "response": response},
            ]
            body = "".join(f"event: {event['type']}\ndata: {json.dumps(dict(event, sequence_number=i))}\n\n"
                           for i, event in enumerate(events)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 8778), Mock)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        case = {"instruction": "Write native-codex-proof into /app/native-proof.txt using the sandbox terminal, then finish."}
        home, public = configure(directory, {"container": container}, case, api_base="http://127.0.0.1:8778/v1")
        report = launch(directory, home, public, case["instruction"], wall_limit=90)
        write_json(directory / "process.json", report)
        if report["exit"] != 0:
            raise RuntimeError((directory / "codex-stderr.log").read_text(encoding="utf-8"))
        proof = execute(container, "cat /app/native-proof.txt")
        assert proof["exit"] == 0 and proof["output"] == "native-codex-proof"
        assert len(requests) == 3 and all(r["model"] == "deepseek-flash" for r in requests)
        names = [t.get("name", t["type"]) for t in requests[0]["tools"]]
        assert not {"exec_command", "shell", "shell_command", "apply_patch", "view_image"}.intersection(names), names
        assert all(r["reasoning"]["effort"] == "none" for r in requests)
        result = {"passed": True, "real_codex_cli": "0.174.0", "mock_model_requests": len(requests),
                  "supplier_calls": 0, "registered_tools": names, "docker_proof": proof,
                  "native_process_seconds": report["seconds"]}
        write_json(directory / "summary.json", result)
        print(json.dumps(result, indent=2))
    finally:
        server.shutdown()
        docker("rm", "-f", container)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="native-codex-smoke")
    smoke(parser.parse_args().label)
