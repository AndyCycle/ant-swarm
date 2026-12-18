import copy
import json
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from ant_swarm.colony import run_colony
from ant_swarm.providers import PROVIDERS, client, endpoint
from ant_swarm.studio import DEFAULT, Board, Handler, Offline, Studio, validate


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.received.append((self.path, self.headers.get("Authorization"), data))
        history = json.loads(data["messages"][-1]["content"])["history"]
        job = json.loads(history[-1]["content"].splitlines()[0])["claimed_work"]
        n = job["revision"]
        answer = (
            dict(name="terminal", arguments={"command": f"put {n + 1}\npart {n + 1}"})
            if n < 3
            else dict(name="finish", arguments={})
        )
        self.send_response(200)
        self.end_headers()
        self.wfile.write(
            json.dumps(
                dict(choices=[dict(message=dict(content=json.dumps(answer)))], usage=dict(total_tokens=42))
            ).encode()
        )


class TestStudio(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = Studio(self.root)

    def server(self, handler):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        httpd.app, httpd.received = self.app, []
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        Thread(target=httpd.serve_forever, daemon=True).start()
        return httpd, f"http://127.0.0.1:{httpd.server_port}"

    def test_mixed_transports_and_no_key_on_disk(self):
        server, url = self.server(Fixture)
        cfg = copy.deepcopy(DEFAULT)
        cfg.update(demo=False, workers=[])
        clients = {}
        for i, name in enumerate(["openai", "claude", "gemini"], 1):
            cfg["workers"].append(dict(provider=name, model="model" + str(i)))
            self.app.configure(dict(provider=name, url=url + "/" + name, key="fixture-secret-" + name))
            clients[i] = self.app.build(cfg["workers"][-1])
        board = Board(cfg["task"], False)
        report = run_colony(
            board.instruction(),
            clients,
            board.execute,
            board.check,
            self.root / "mixed",
            workers=3,
            max_calls=4,
            quantum=1,
            coordination="traces",
            evidence_format="records",
        )
        self.assertEqual(report["status"], "candidate_delivered")
        self.assertEqual(board.data, ["part 1", "part 2", "part 3"])
        self.assertEqual([r[2]["model"] for r in server.received], ["model1", "model2", "model3", "model1"])
        for row, name in zip(server.received, ("openai", "claude", "gemini", "openai")):
            self.assertEqual(row[0], "/" + name + "/chat/completions")
            self.assertEqual(row[1], "Bearer fixture-secret-" + name)
            self.assertNotIn("fixture-secret-", str(row[2]))
        self.assertNotIn("fixture-secret-", json.dumps(self.app.providers()))
        for f in self.root.rglob("*"):
            if f.is_file():
                self.assertNotIn(b"fixture-secret-", f.read_bytes())

    def test_provider_presets_and_endpoint_boundaries(self):
        with patch.dict("os.environ", {"OPENAI_API_KEY": "fixture-secret"}, clear=True):
            for p in PROVIDERS:
                if p not in ("demo", "codex", "custom"):
                    m = client(p, "test", session_key="fixture")
                    self.assertTrue(m.transport.url.endswith("/chat/completions"))
            with self.assertRaises(ValueError):
                client("openai", "test", base_url="https://example.org/v1")
            for url in (
                "file:///tmp",
                "http://example.org",
                "https://name:pass@example.org",
                "https://host/?key=x",
            ):
                with self.assertRaises(ValueError):
                    endpoint("custom", url)

    def test_compact_saves_claim_bytes(self):
        sizes = []
        for compact in (False, True):
            row = self.app.detail(self.app.start(dict(DEFAULT, compact=compact), sample=True)["id"])
            self.assertEqual(row["data"], ["points"] * 3)
            self.assertEqual(row["status"], "candidate_delivered")
            sizes.append(sum(e["bytes"] for e in row["events"] if e["event"] == "evidence_view"))
        self.assertLess(sizes[1], sizes[0])

    def test_limits_and_no_shell(self):
        with self.assertRaises(ValueError):
            validate(dict(DEFAULT, demo=False))
        with self.assertRaises(ValueError):
            validate(dict(DEFAULT, budget=37))
        with self.assertRaises(ValueError):
            run_colony("test", {1: Offline()}, None, None, self.root, workers=2)
        board = Board(DEFAULT["task"], False)
        self.assertEqual(board.execute("echo invalid")["exit"], 1)
        self.assertEqual(board.execute("put 1\ncontent")["exit"], 0)
        self.assertEqual(board.execute("read 1")["output"], "content")

    def test_loopback_and_origin(self):
        _, url = self.server(Handler)
        with urlopen(url + "/") as response:
            self.assertIn(b"Ant Swarm", response.read())
        for wrong in [{"Origin": "https://example.org"}, {"Host": "example.org"}, {"X-Studio": "0"}]:
            headers = {"Origin": url, "X-Studio": "1", **wrong}
            with self.assertRaises(HTTPError) as cm:
                urlopen(Request(url + "/start", json.dumps(DEFAULT).encode(), headers))
            self.assertEqual(cm.exception.code, 403)
            cm.exception.close()
        self.assertIsNone(self.app.active)
