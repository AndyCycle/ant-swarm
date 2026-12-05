"""A local request budget and usage logger for agent benchmark model calls."""

import json
import os
import time
from collections import Counter
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .usable_agents import OUTPUT

MAX_CALLS = 36
MAX_TOKENS = 3072
KEY = os.environ.pop("ANT_SWARM_DEEPSEEK_KEY")
COUNTS = Counter()
LOCK = Lock()
for log_path in OUTPUT.glob("*/*/requests.jsonl"):
    COUNTS[log_path.parent.parent.name, log_path.parent.name] = len(log_path.read_text(encoding="utf-8").splitlines())


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        parts = self.path.strip("/").split("/")
        if len(parts) != 5 or parts[2:] != ["v1", "chat", "completions"]:
            self.send_error(404)
            return
        arm, case = parts[:2]
        if arm not in ("ant-signals", "mini-swe-native", "aider-architect") or "/" in case or ".." in case:
            self.send_error(404)
            return
        with LOCK:
            if COUNTS[arm, case] >= MAX_CALLS:
                self.send_error(429, "Benchmark request budget exhausted")
                return
            COUNTS[arm, case] += 1
            index = COUNTS[arm, case]
        request_body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        request_body.update(model="deepseek-flash", max_tokens=MAX_TOKENS,
                            thinking={"type": "disabled"}, stream=False)
        request_body.pop("stream_options", None)
        started = time.monotonic()
        status = 200
        try:
            request = Request("https://api.deepseek.com/chat/completions", json.dumps(request_body).encode(),
                              {"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
            with urlopen(request, timeout=90) as response:
                body = response.read()
        except HTTPError as exc:
            status, body = exc.code, exc.read()
        except OSError as exc:
            status, body = 502, json.dumps({"error": {"message": type(exc).__name__, "type": "gateway_error"}}).encode()
        response_data = json.loads(body)
        event = {"request": index, "status": status, "utc": datetime.now(UTC).isoformat(),
                 "requested_model": "deepseek-flash", "thinking": "disabled", "max_output_tokens": MAX_TOKENS,
                 "seconds": round(time.monotonic() - started, 4),
                 "usage": response_data.get("usage"), "model": response_data.get("model")}
        path = OUTPUT / arm / case / "requests.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with LOCK, path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(event) + "\n")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print("Model gateway listening on 127.0.0.1:8769", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8769), Gateway).serve_forever()
