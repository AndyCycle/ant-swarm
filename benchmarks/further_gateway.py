"""Shared hard request caps and actual time-band accounting for the further run."""

import json
import os
import time
from collections import Counter
from datetime import UTC, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .usable_agents import OUTPUT

ARMS = ("ant-signals", "loopx-matched", "mini-swe-native", "aider-interactive")
KEY = os.environ.pop("ANT_SWARM_DEEPSEEK_KEY")
NOT_BEFORE = datetime.fromisoformat(os.environ["ANT_SWARM_API_NOT_BEFORE"])
COUNTS = Counter({(p.parent.parent.name, p.parent.name): len(p.read_text().splitlines())
                  for p in OUTPUT.glob("*/*/requests.jsonl")})
LOCK = Lock()


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if len(parts) != 3 or parts[0] not in ARMS or parts[2] != "budget":
            self.send_error(404)
            return
        with LOCK:
            body = json.dumps({"used": COUNTS[parts[0], parts[1]], "limit": 36}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        parts = self.path.strip("/").split("/")
        if (len(parts) != 5 or parts[2:] != ["v1", "chat", "completions"]
                or parts[0] not in ARMS or ".." in parts[1]):
            self.send_error(404)
            return
        requested_at = datetime.now(UTC)
        if requested_at < NOT_BEFORE:
            self.send_error(503, "Benchmark forwarding starts at the declared offpeak window")
            return
        arm, case = parts[:2]
        with LOCK:
            if COUNTS[arm, case] >= 36:
                self.send_error(429, "Benchmark request budget exhausted")
                return
            COUNTS[arm, case] += 1
            index = COUNTS[arm, case]
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        payload.update(model="deepseek-flash", max_tokens=3072, thinking={"type": "disabled"}, stream=False)
        payload.pop("stream_options", None)
        began, status = time.monotonic(), 200
        try:
            request = Request("https://api.deepseek.com/chat/completions", json.dumps(payload).encode(),
                              {"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
            with urlopen(request, timeout=90) as response:
                body = response.read()
        except HTTPError as exc:
            status, body = exc.code, exc.read()
        except OSError as exc:
            status, body = 502, json.dumps({"error": {"message": type(exc).__name__, "type": "gateway_error"}}).encode()
        response_data = json.loads(body)
        local = requested_at.astimezone(timezone(timedelta(hours=8)))
        peak = local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18)
        event = {"request": index, "status": status, "utc": datetime.now(UTC).isoformat(),
                 "requested_at_utc": requested_at.isoformat(), "requested_model": "deepseek-flash",
                 "thinking": "disabled", "max_output_tokens": 3072, "peak": peak,
                 "seconds": round(time.monotonic() - began, 4),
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
    print(f"Gateway ready; forwarding not before {NOT_BEFORE.isoformat()}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8769), Gateway).serve_forever()
