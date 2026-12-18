"""Windowed launcher. Service lifetime is scoped to the desktop application."""

import os
from pathlib import Path
import sys
from threading import Event, Thread

import webview

from ant_swarm.studio import DEFAULT, Handler, Studio, ThreadingHTTPServer


def main():
    smoke = "--smoke" in sys.argv
    root = (
        Path(os.environ["LOCALAPPDATA"])
        if sys.platform == "win32"
        else Path.home() / "Library/Application Support"
    )
    root = root / "Ant Swarm Studio"
    if smoke:
        import tempfile

        root = Path(tempfile.mkdtemp(prefix="swarm-check-"))
    ready = Event()

    class DesktopHandler(Handler):
        def do_GET(self):
            if self.path == "/rendered" and self.valid_host():
                self.send(b"", 204)
                ready.set()
                return
            super().do_GET()

    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0 if smoke else 18765), DesktopHandler)
    except OSError:
        webview.create_window(
            "Ant Swarm Studio",
            html="<p>应用已打开或本机端口 18765 正在使用。请先关闭现有窗口。</p>",
            width=400,
            height=160,
        )
        webview.start()
        return
    server.app = Studio(root / "runs")
    if not server.app.history():
        server.app.start(DEFAULT, sample=True)
    Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/" + ("#smoke" if smoke else "")
    webview.settings["ALLOW_DOWNLOADS"] = True
    window = webview.create_window(
        "Ant Swarm Studio",
        url,
        width=1380,
        height=900,
        min_size=(960, 680),
        background_color="#f5f7f5",
        hidden=smoke,
    )
    ok = False

    def verify():
        nonlocal ok
        ok = ready.wait(25)
        window.destroy()

    def closing():
        if server.app.active:
            return window.create_confirmation_dialog(
                "Ant Swarm Studio", "仍有任务正在运行，关闭将中断任务。确认关闭？"
            )

    window.events.closing += closing
    webview.start(
        verify if smoke else None,
        private_mode=smoke,
        storage_path=str(root / "webview"),
        gui="edgechromium" if sys.platform == "win32" else "cocoa",
    )
    server.app.stop.set()
    server.shutdown()
    server.server_close()
    if smoke and not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
