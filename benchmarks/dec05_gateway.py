"""Native Chat/Responses forwarding, one shared budget and auditable usage."""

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

ARMS = {"ant-signals", "loopx-matched", "mini-swe-native", "aider-interactive", "codex-deepseek"}
LOCK = Lock()
COUNTS = Counter({(p.parent.parent.name, p.parent.name): len(p.read_text().splitlines())
                  for p in OUTPUT.glob("*/*/requests.jsonl")})
KEY = None


def final_response(body):
    events = [json.loads(line[5:]) for line in body.decode().splitlines() if line.startswith("data:")]
    completed = [event["response"] for event in events
                 if event["type"] in ("response.completed", "response.incomplete", "response.failed")]
    assert len(completed) == 1, "Responses stream must include its final response"
    return completed[0]


def normalized_usage(raw, protocol):
    if raw is None:
        return None
    if protocol == "chat":
        return raw
    cached = raw["input_tokens_details"]["cached_tokens"]
    prompt, output = raw["input_tokens"], raw["output_tokens"]
    assert 0 <= cached <= prompt and prompt + output == raw["total_tokens"]
    return {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": raw["total_tokens"],
            "prompt_cache_hit_tokens": cached, "prompt_cache_miss_tokens": prompt - cached,
            "reasoning_tokens": raw.get("output_tokens_details", {}).get("reasoning_tokens")}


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
        protocol = ("responses" if len(parts) == 4 and parts[2:] == ["v1", "responses"]
                    else "chat" if len(parts) == 5 and parts[2:] == ["v1", "chat", "completions"] else None)
        if protocol is None or parts[0] not in ARMS or ".." in parts[1]:
            self.send_error(404)
            return
        arm, case = parts[:2]
        directory = OUTPUT / arm / case
        directory.mkdir(parents=True, exist_ok=True)
        with LOCK:
            if COUNTS[arm, case] >= 36:
                with (directory / "budget-denials.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"utc": datetime.now(UTC).isoformat(), "limit": 36}) + "\n")
                self.send_error(429, "Shared task model-request budget exhausted")
                return
            COUNTS[arm, case] += 1
            index = COUNTS[arm, case]
        assert self.headers.get("Content-Encoding", "identity") == "identity"
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert payload["model"] == "deepseek-flash", "All roles must use the frozen model alias"
        if protocol == "responses":
            payload.update(max_output_tokens=3072, reasoning={**(payload.get("reasoning") or {}), "effort": "none"})
            assert not any(tool.get("type") in {"web_search", "deepseek_web_search", "deepseek_read_url"}
                           for tool in payload.get("tools", [])), "Web tools are outside this benchmark"
        else:
            payload.update(max_tokens=3072, thinking={"type": "disabled"}, stream=False)
            payload.pop("stream_options", None)
        (directory / f"request-{index:02d}.json").write_text(json.dumps(payload), encoding="utf-8")
        requested = datetime.now(UTC)
        began, status = time.monotonic(), 200
        remote = "responses" if protocol == "responses" else "chat/completions"
        try:
            request = Request("https://api.deepseek.com/" + remote, json.dumps(payload).encode(),
                              {"Content-Type": "application/json", "Authorization": "Bearer " + KEY})
            with urlopen(request, timeout=100) as response:
                body = response.read()
                content_type = response.headers.get("Content-Type", "application/json")
        except HTTPError as exc:
            status, body, content_type = exc.code, exc.read(), "application/json"
        except OSError as exc:
            status, body, content_type = 502, json.dumps({"error": {"message": type(exc).__name__}}).encode(), "application/json"
        is_sse = protocol == "responses" and payload.get("stream") and status == 200
        response_data = final_response(body) if is_sse else json.loads(body)
        suffix = "sse" if is_sse else "json"
        (directory / f"response-{index:02d}.{suffix}").write_bytes(body)
        local = requested.astimezone(timezone(timedelta(hours=8)))
        raw_usage = response_data.get("usage")
        row = {"request": index, "protocol": protocol, "status": status, "requested_at_utc": requested.isoformat(),
               "utc": datetime.now(UTC).isoformat(), "requested_model": payload["model"], "thinking": "disabled",
               "max_output_tokens": 3072, "seconds": round(time.monotonic() - began, 4),
               "peak": local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18),
               "usage": normalized_usage(raw_usage, protocol), "raw_usage": raw_usage,
               "model": response_data.get("model"), "response_status": response_data.get("status")}
        with LOCK, (directory / "requests.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            with LOCK, (directory / "client-disconnects.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"request": index, "utc": datetime.now(UTC).isoformat()}) + "\n")


if __name__ == "__main__":
    KEY = os.environ.pop("ANT_SWARM_DEEPSEEK_KEY")
    print("Native DeepSeek Chat/Responses benchmark gateway ready on8769", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8769), Gateway).serve_forever()
