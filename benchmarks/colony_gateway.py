"""Reuse the original provider protocol and per-task budget with two new arms."""

import getpass
import os
from http.server import ThreadingHTTPServer

from . import dec05_gateway as gateway


if __name__ == "__main__":
    gateway.ARMS.update({"ant-checked", "ant-colony"})
    gateway.KEY = os.environ.pop("ANT_SWARM_DEEPSEEK_KEY", None) or getpass.getpass("DeepSeek API key: ")
    print("Colony DeepSeek gateway ready on8769; shared36 requests per arm/task", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 8769), gateway.Gateway).serve_forever()
