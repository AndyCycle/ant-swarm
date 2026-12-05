"""Checks derived exclusively from visible task contracts and candidate files."""

import json
import shlex


def public_checks(case, execute):
    kind = case["benchmark"]
    if kind == "bird-sql-mini-dev":
        code = """import subprocess,sqlite3,re
p=subprocess.run(['python','solution.py'],capture_output=True,text=True,timeout=45)
assert p.returncode == 0, p.stderr
sql=p.stdout.strip()
assert re.match(r'(?is)^(select|with)\\b',sql), 'stdout must be one SELECT/WITH query'
c=sqlite3.connect('file:database.sqlite?mode=ro',uri=True)
c.execute(sql).fetchall()
print('PASS: runnable Python prints one executable read-only SQLite query. Semantic answer not checked.')
"""
        command = "python -c " + shlex.quote(code)
        name = "sql-delivery-contract"
    elif kind == "infiagent-dabench":
        code = """import subprocess,re
p=subprocess.run(['python','solution.py'],capture_output=True,text=True,timeout=60)
assert p.returncode == 0,p.stderr
assert re.search(r'@[^\\[\\]\\n]+\\[[^\\]\\n]+\\]',p.stdout),'Missing @name[value] answer'
print(p.stdout)
print('PASS: execution and public answer format only. Numerical correctness not checked.')
"""
        command = "python -c " + shlex.quote(code)
        name = "analysis-delivery-contract"
    elif kind == "bigcodebench-hard":
        command = "python -m py_compile solution.py && python -m doctest solution.py"
        name = "python-syntax-and-visible-doctests"
    elif kind == "swe-bench-multilingual":
        command = "cd /testbed && git diff --check"
        name = "patch-whitespace-contract"
    else:
        command = "python environment.py observe"
        result = execute(command)
        if result["exit"]:
            return [dict(name="public-observation", command=command, status="fail", **result)]
        observation = json.loads(result["output"])
        if kind == "scienceworld":
            status = "pass" if observation["score"] >= 100 else "fail"
            note = "Public simulator score; inspect observations and remaining moves."
        elif kind in ("appworld", "intercode-ctf"):
            status = "pass" if observation.get("done") else "fail"
            note = "Submission/episode status only; hidden goal/flag correctness is not exposed."
        else:
            status = "unknown"
            note = "ALFWorld done can mean step exhaustion. Check the actual required actions; no hidden reward is exposed."
        return [dict(name="public-task-state", command=command, status=status,
                     output=json.dumps({"observation": observation, "verification_scope": note}), exit=0)]
    result = execute(command)
    return [dict(name=name, command=command, status="pass" if result["exit"] == 0 else "fail", **result)]
