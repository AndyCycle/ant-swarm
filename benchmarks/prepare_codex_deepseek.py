"""Freeze the official provider catalog separately from the user's Codex config."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from html.parser import HTMLParser
from urllib.request import urlopen

from .usable_agents import ROOT, write_json

DIRECTORY = ROOT / "runs/bench-inputs/codex-deepseek-eval"
URL = "https://api-docs.deepseek.com/quick_start/agent_integrations/codex/"


class CodeBlocks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_pre = self.in_code = False
        self.parts, self.blocks = [], []

    def handle_starttag(self, tag, attrs):
        if tag == "pre":
            self.in_pre = True
        if tag == "code" and self.in_pre:
            self.in_code, self.parts = True, []

    def handle_endtag(self, tag):
        if tag == "code" and self.in_code:
            self.blocks.append("".join(self.parts))
            self.in_code = False
        if tag == "pre":
            self.in_pre = False

    def handle_data(self, data):
        if self.in_code:
            self.parts.append(data)


def prepare():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    html = urlopen(URL, timeout=60).read()
    (DIRECTORY / "official-codex-integration.html").write_bytes(html)
    document = CodeBlocks()
    document.feed(html.decode())
    catalogs = [json.loads(block) for block in document.blocks if block.lstrip().startswith("{")]
    assert len(catalogs) == 1
    official = catalogs[0]
    assert {m["slug"] for m in official["models"]} == {"deepseek-flash", "deepseek-v4-pro"}
    write_json(DIRECTORY / "models.official.json", official)
    flash = next(m for m in official["models"] if m["slug"] == "deepseek-flash")
    flash.update(shell_type="disabled", apply_patch_tool_type=None, default_reasoning_level="none")
    flash["supported_reasoning_levels"].insert(0, {"effort": "none", "description": "Non-thinking benchmark mode"})
    write_json(DIRECTORY / "models.benchmark.json", {"models": [flash]})
    write_json(DIRECTORY / "catalog-provenance.json", {
        "utc": datetime.now(UTC).isoformat(), "url": URL, "html_sha256": sha256(html).hexdigest(),
        "changes": {"shell_type": "disabled", "apply_patch_tool_type": None,
                    "default_reasoning_level": "none", "added_reasoning_level": "none",
                    "model_filter": "deepseek-flash only"},
        "purpose": "Use the original Codex model instructions with the shared Docker MCP executor and non-thinking Flash.",
    })
    print("Prepared official and benchmark catalogs", DIRECTORY)


if __name__ == "__main__":
    prepare()
