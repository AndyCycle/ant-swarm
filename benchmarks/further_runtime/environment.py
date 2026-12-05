"""Public stateful benchmark bridge. State and private scoring live elsewhere."""

import json
import sys
from pathlib import Path
from urllib.request import Request, urlopen

url = json.loads(Path(__file__).with_name("environment.json").read_text())["url"]
if len(sys.argv) == 1 or sys.argv[1] == "observe":
    request = Request(url + "/observe")
else:
    request = Request(url + "/step", json.dumps({"command": " ".join(sys.argv[1:])}).encode(),
                      {"Content-Type": "application/json"})
with urlopen(request, timeout=110) as response:
    print(json.dumps(json.load(response), ensure_ascii=False, indent=2))
