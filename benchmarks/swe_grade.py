"""Run SWE-bench 5.0.2 with Linux line endings for container inputs."""

import runpy
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    write_text = Path.write_text

    def write_container_input(path, text, encoding=None, errors=None, newline=None):
        if path.name in {"patch.diff", "eval.sh"}:
            newline = "\n"
        return write_text(path, text, encoding, errors, newline)

    with patch.object(Path, "write_text", write_container_input):
        runpy.run_module("swebench.harness.run_evaluation", run_name="__main__")
