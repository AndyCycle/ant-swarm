"""Reuse one Docker transport per candidate. Every action gets a fresh shell."""

from contextlib import contextmanager
import json
import subprocess


DRIVER = """
import json
import subprocess
import sys

limit = int(sys.argv[1])
for line in sys.stdin:
    command = json.loads(line)
    proc = subprocess.run(
        ["timeout", "--kill-after=3", str(limit), "bash", "-lc", command],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=limit + 10,
    )
    output = (proc.stdout + proc.stderr).decode("utf-8", "replace")
    print(json.dumps({"exit": proc.returncode, "output": output}), flush=True)
"""


@contextmanager
def terminal(container, timeout):
    args = ["docker", "exec", "-i", "-w", "/app", container, "python", "-I", "-u", "-c", DRIVER, str(timeout)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def execute(command):
            process.stdin.write((json.dumps(command) + "\n").encode())
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise RuntimeError("Candidate command transport closed before returning its result")
            return json.loads(line)

        try:
            yield execute
        finally:
            process.stdin.close()
        if process.wait(timeout=20):
            raise RuntimeError("Candidate command transport exited with an error")
