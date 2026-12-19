"""Loopback-only control panel for the shared evidence colony."""

import argparse
import json
import webbrowser
from datetime import datetime
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from .colony import TRACE_TOOLS, run_colony
from .models import ModelError, Reply
from .orchestration import execute_flow, validate_flow
from .providers import PROVIDERS, catalog, client, endpoint
from .routing import Trails

DEMO = dict(
    title="排行榜字段迁移",
    goal="将 score 迁移为 points，同步 API、文档与排行榜。",
    items=["API", "文档", "排行榜"],
)
DEFAULT = dict(
    task=DEMO,
    demo=True,
    strategy="traces",
    budget=36,
    quantum=1,
    compact=True,
    workers=[dict(provider="demo", model="Mock") for _ in range(3)],
)


class Board:
    """An in-memory artifact store. Never interpret model output as shell commands."""

    def __init__(self, task, demo):
        self.task, self.demo = task, demo
        self.data = ["score" if demo else "" for _ in task["items"]]

    def check(self):
        return [
            dict(
                name=f"{i + 1} {label}",
                status="pass" if (self.data[i] == "points" if self.demo else self.data[i].strip()) else "fail",
                output=f"item {i + 1}: {len(self.data[i])} characters",
            )
            for i, label in enumerate(self.task["items"])
        ]

    def execute(self, command):
        op, _, rest = command.strip().partition(" ")
        number, _, content = rest.partition("\n")
        if number in [str(i + 1) for i in range(len(self.data))]:
            index = int(number) - 1
            if op == "read":
                return dict(exit=0, output=self.data[index])
            if op == "put" and content.strip() and len(content) <= 16000:
                self.data[index] = content.strip()
                return dict(exit=0, output=f"saved item {number}")
        return dict(exit=1, output="Use read N or put N followed by a newline and 1..16000 characters.")

    def instruction(self):
        return json.dumps(self.task, ensure_ascii=False) + (
            "\nUse terminal with the literal command 'put N' then a newline then the complete text of "
            "one deliverable. N is its 1-based item number. 'read N' retrieves it. No shell or other "
            "commands. First write item 1. Then work on the first failing item. Avoid duplicate writes. "
            "When all items pass call finish. Do not use add_check. "
            + (
                "Each item's entire new value must be exactly points."
                if self.demo
                else "Write usable final content in the user's language. Checks only confirm non-empty text."
            )
        )


class Offline:
    def __init__(self, pause=None):
        self.pause = pause

    def generate(self, messages, **kwargs):
        if self.pause and self.pause.wait(0.38):
            raise ModelError("stopped")
        header = json.loads(messages[-1]["content"].splitlines()[0])
        signal = header["claimed_work"]
        task = messages[1]["content"]
        if not signal["revision"] and "\nUpstream artifacts" in task:
            index = json.loads(task.splitlines()[-1])
            missing = [key for key, entry in index.items() if "value" not in entry]
            if missing:
                return Reply(
                    "",
                    model="Mock",
                    tool_calls=[
                        dict(
                            id=f"source-{key}",
                            type="function",
                            function=dict(name="terminal", arguments=json.dumps(dict(command="source " + key))),
                        )
                        for key in missing
                    ],
                )
        n = signal["signal"].removeprefix("check:").partition(" ")[0] if signal["revision"] else "1"
        name, args = ("terminal", {"command": f"put {n}\npoints"}) if n.isdigit() else ("finish", {})
        return Reply(
            "",
            model="Mock",
            tool_calls=[
                dict(
                    id="demo-" + str(signal["revision"]),
                    type="function",
                    function=dict(name=name, arguments=json.dumps(args)),
                )
            ],
        )


def validate(config, *, stage=False):
    workers = config["workers"]
    if not isinstance(workers, list) or not 1 <= len(workers) <= 3:
        raise ValueError("请选择 1 到 3 个 worker")
    if config["strategy"] not in ("adaptive", "traces") or not all(
        type(config[k]) is int and 1 <= config[k] <= cap for k, cap in [("budget", 36), ("quantum", 6)]
    ):
        raise ValueError("预算或调度参数不正确")
    task = DEMO if config["demo"] and not stage else config["task"]
    if not isinstance(task["items"], list) or not 1 <= len(task["items"]) <= 12:
        raise ValueError("请填写 1 至 12 项交付物")
    if not all(
        isinstance(v, str) and v.strip() and len(v) <= length
        for v, length in [(task["title"], 80), (task["goal"], 8000), *((i, 100) for i in task["items"])]
    ):
        raise ValueError("请检查任务标题、目标及交付物名称")
    selected = []
    for w in workers:
        p, model = w["provider"], w["model"]
        if p not in PROVIDERS or not isinstance(model, str) or not 1 <= len(model.strip()) <= 180:
            raise ValueError("请填写有效模型 ID")
        if p == "demo" and not config["demo"]:
            raise ValueError("自定义任务请将全部模拟 worker 切换到真实模型")
        selected.append(dict(provider=p, model=model.strip()))
    return dict(
        workers=selected,
        task=dict(title=task["title"], goal=task["goal"], items=task["items"]),
        demo=bool(config["demo"]),
        strategy=config["strategy"],
        budget=config["budget"],
        quantum=config["quantum"],
        compact=bool(config["compact"]),
    )


class Studio:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock, self.stop = Lock(), Event()
        self.settings = {}
        self.paths = {}
        self.active = None

    def providers(self):
        values = catalog()
        for name, (url, key) in self.settings.copy().items():
            values[name].update(url=url, configured=bool(key) or name in ("ollama", "local"), session=True)
        return values

    def configure(self, data):
        p = data["provider"]
        if p not in PROVIDERS or p in ("codex", "demo"):
            raise ValueError("该供应商无需配置")
        if data.get("reset"):
            self.settings.pop(p, None)
        else:
            url = endpoint(p, data["url"].strip())
            key = data["key"].strip()
            if not key and p not in ("ollama", "local"):
                raise ValueError("请输入密钥，或使用服务端环境变量")
            if not key.isascii() or any(c.isspace() for c in key):
                raise ValueError("密钥格式错误")
            self.settings[p] = url, key
        return self.providers()

    def build(self, worker):
        p = worker["provider"]
        if p == "demo":
            return Offline()
        url, key = self.settings.get(p, (None, None))
        return client(p, worker["model"], session_key=key, base_url=url)

    def probe(self, data):
        model = self.build(data)
        reply = model.generate(
            [dict(role="user", content="Choose finish with no arguments.")],
            tools=TRACE_TOOLS[-1:],
            tool_choice="required",
        )
        if not reply.tool_calls or reply.tool_calls[0]["function"]["name"] != "finish":
            raise ModelError("invalid_decision")
        return {"ok": True}

    def start(self, raw, *, sample=False):
        cfg = validate(raw)
        with self.lock:
            if self.active:
                raise ValueError("请等当前任务结束")
            clients = {i: self.build(w) for i, w in enumerate(cfg["workers"], 1)}
            key = uuid4().hex
            folder = self.root / key
            folder.mkdir()
            info = dict(id=key, config=cfg, sample=sample, time=datetime.now().isoformat(timespec="seconds"))
            (folder / "run.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf8")
            self.active = key
            self.stop.clear()
        if sample:
            self.run(folder, cfg, clients, sample)
        else:
            Thread(target=self.run, args=(folder, cfg, clients, sample), daemon=True).start()
        return info

    def flows(self):
        with self.lock:
            entries = [json.loads(p.read_bytes()) for p in (self.root / "flows").glob("*/plan.json")]
        return sorted(entries, key=lambda x: x["time"], reverse=True)

    def flow_detail(self, key):
        if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("无效记录")
        folder = self.root / "flows" / key
        info = json.loads((folder / "plan.json").read_bytes())
        with self.lock:
            status = folder / "progress.json"
            info.update(
                json.loads(status.read_bytes()) if status.exists() else dict(status="running", stages={})
            )
            if key != self.active and info["status"] == "running":
                info["status"] = "interrupted"
        return info

    def start_flow(self, raw):
        plan = validate_flow(raw, validate)
        with self.lock:
            if self.active:
                raise ValueError("请等当前任务结束")
            clients = {
                n["id"]: {
                    i: Offline(self.stop) if w["provider"] == "demo" else self.build(w)
                    for i, w in enumerate(n["config"]["workers"], 1)
                }
                for n in plan["nodes"]
            }
            key = uuid4().hex
            folder = self.root / "flows" / key
            folder.mkdir(parents=True)
            info = dict(id=key, plan=plan, time=datetime.now().isoformat(timespec="seconds"))
            (folder / "plan.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf8")
            self.stop.clear()
            self.active = key

        def publish(data):
            with self.lock:
                (folder / "progress.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")

        def background():
            try:
                # Scope to this topology and its endpoints. Never share rates across unrelated plans.
                scope = sha256(json.dumps([plan["title"], plan["nodes"]], sort_keys=True).encode()).digest()
                trails = self.paths.setdefault(scope, Trails()) if plan["learn"] else Trails()
                execute_flow(plan, folder, clients, Board, self.stop, publish, trails=trails)
            except Exception as exc:  # noqa: BLE001
                print("Flow error", key, type(exc).__name__, flush=True)
                publish(dict(status="internal_error", stages={}))
            finally:
                with self.lock:
                    self.active = None

        Thread(target=background, daemon=True).start()
        return info

    def run(self, folder, cfg, clients, sample):
        board = Board(cfg["task"], cfg["demo"])
        begin = monotonic()
        stop = self.stop

        class Cancellable:
            def __init__(self, inner):
                self.inner = inner

            def generate(self, *args, **kwargs):
                if stop.is_set() or (isinstance(self.inner, Offline) and not sample and stop.wait(0.75)):
                    raise ModelError("stopped")
                response = self.inner.generate(*args, **kwargs)
                if stop.is_set():
                    raise ModelError("stopped")
                return response

        try:
            result = run_colony(
                board.instruction(),
                {i: Cancellable(m) for i, m in clients.items()},
                board.execute,
                board.check,
                folder,
                workers=len(clients),
                max_calls=cfg["budget"],
                quantum=1 if cfg["demo"] else cfg["quantum"],
                coordination=cfg["strategy"],
                evidence_format="records" if cfg["compact"] else "json",
                pack_evidence=cfg["compact"],
            )
            status = "stopped" if stop.is_set() else result["status"]
        except Exception as exc:  # noqa: BLE001 - report background job failure without logging secrets
            # Do not expose exception messages that may contain request details.
            print("Studio error", folder.name, type(exc).__name__, flush=True)
            status = "internal_error"
        try:
            result = dict(
                status=status, seconds=round(monotonic() - begin, 2), data=board.data, checks=board.check()
            )
            tmp = folder / "result.tmp"
            tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
            tmp.replace(folder / "result.json")
        finally:
            with self.lock:
                self.active = None

    def history(self):
        with self.lock:
            rows = [json.loads(p.read_bytes()) for p in self.root.glob("*/run.json")]
        return sorted(rows, key=lambda x: x["time"], reverse=True)

    def detail(self, key):
        if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("无效记录")
        folder = self.root / key
        record = json.loads((folder / "run.json").read_bytes())
        events = folder / "events.jsonl"
        lines = events.read_bytes().splitlines(keepends=True) if events.exists() else ()
        record["events"] = [json.loads(line) for line in lines if line.endswith(b"\n")]
        result = folder / "result.json"
        if result.exists():
            record.update(json.loads(result.read_bytes()))
        else:
            record["status"] = "running" if key == self.active else "interrupted"
        return record


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, code=200, mime="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.valid_host():
            return self.send({}, 403)
        if self.path == "/favicon.ico":
            return self.send(b"", 204)
        app = self.server.app
        static = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
            "/art.js": ("art.js", "text/javascript"),
            "/flow.js": ("flow.js", "text/javascript"),
            "/flow.css": ("flow.css", "text/css"),
        }
        for p in PROVIDERS:
            if p not in ("custom", "demo"):
                static["/" + p + ".svg"] = (p + ".svg", "image/svg+xml")
        if self.path in static:
            file, mime = static[self.path]
            return self.send((Path(__file__).parent / "studio_ui" / file).read_bytes(), mime=mime)
        if self.path == "/api":
            return self.send(
                dict(
                    providers=app.providers(),
                    history=app.history(),
                    defaults=DEFAULT,
                    active=app.active,
                    flows=app.flows(),
                )
            )
        if self.path.startswith(("/run/", "/flow/")):
            try:
                return self.send(
                    app.flow_detail(self.path[6:])
                    if self.path.startswith("/flow/")
                    else app.detail(self.path[5:])
                )
            except (ValueError, FileNotFoundError):
                pass
        self.send({}, 404)

    def do_POST(self):
        if (
            not self.valid_host()
            or self.headers.get("Origin") != "http://" + self.headers["Host"]
            or self.headers.get("X-Studio") != "1"
        ):
            return self.send({}, 403)
        app = self.server.app
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= (524288 if self.path == "/flow" else 65536):
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(size))
            if self.path == "/stop":
                with app.lock:
                    if data["id"] == app.active:
                        app.stop.set()
                return self.send({})
            action = {
                "/start": app.start,
                "/flow": app.start_flow,
                "/configure": app.configure,
                "/probe": app.probe,
            }[self.path]
            self.send(action(data))
        except (ModelError, ValueError) as e:
            self.send(dict(error=str(e)), 400)
        except (KeyError, TypeError, AttributeError):
            self.send(dict(error="配置无效"), 400)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--out", default="runs/studio")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.app = Studio(args.out)
    if not server.app.history():
        server.app.start(DEFAULT, sample=True)
    url = f"http://127.0.0.1:{server.server_port}/"
    print("Ant Swarm Studio " + url, flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
