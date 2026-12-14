"""Freeze explicit local import edges and file hashes without importing the source modules."""

import argparse
import ast
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile


REVISION = "be85048ca264433d901409a085c0397a9936450a"
ENTRIES = ("ant_swarm.__main__", "examples.llm_colony", "benchmarks.audit_coordination",
           "benchmarks.run_coordination", "benchmarks.verify_closed_prefix")
ADDITIONAL = tuple("benchmarks." + name for name in (
    "summarize_colony_eval", "run_codex_dec05", "matched_executor", "run_new_domains_dec05",
    "validate_dec05_artifacts", "compare_swepro", "run_usable_agents", "colony_executor", "run_further",
    "validate_colony_eval", "summarize_dec05", "compare_loopx", "audit_ant_design_dec05", "audit_dec05",
    "loopx_matched", "run_expanded", "run_colony_eval", "resume_colony_fmt", "matched_executor_dec05",
    "run_cross_domain",
))


def manifest(entries=ENTRIES):
    archive = subprocess.check_output(["git", "archive", "--format=zip", REVISION,
                                       "ant_swarm", "examples", "benchmarks"])
    with ZipFile(BytesIO(archive)) as source:
        files = {p.removesuffix(".py").replace("/", ".").removesuffix(".__init__"): source.read(p)
                 for p in source.namelist() if p.endswith(".py") and p.count("/") == 1}
    modules = {}

    def visit(name):
        if name in modules:
            return
        data = files[name]
        imports = set()
        for node in ast.walk(ast.parse(data)):
            if isinstance(node, ast.Import):
                imports.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                base = name.split(".")[0] + "." if node.level else ""
                base = (base + (node.module or "")).rstrip(".")
                for alias in node.names:
                    full = base + "." + alias.name
                    imports.add(full if full in files else base)
        inputs = sorted((imports & files.keys()) - {name})
        modules[name] = dict(inputs=inputs, source=sha256(data).hexdigest())
        for dep in inputs:
            visit(dep)

    for entry in entries:
        visit(entry)
    return dict(revision=REVISION, entries=entries, modules=modules)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--additional", action="store_true", help="Use the 20 additional scheduling roots")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    inputs = manifest(ADDITIONAL if args.additional else ENTRIES)
    args.out.write_text(json.dumps(inputs, indent=2) + "\n", encoding="utf-8")
