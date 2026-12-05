"""Public terminal bridge. Contains neither reference patches nor CTF gold."""
import json
import subprocess
import sys
from pathlib import Path

CONFIG = json.loads(Path('/app/environment.json').read_text())
STATE = Path('/tmp/antswarm-submission.json')
command = sys.argv[1]
if CONFIG['kind']=='intercode-ctf' and (command=='observe' or command=='submit' or command.startswith('submit ')):
    from urllib.request import Request,urlopen
    body=None if command=='observe' else json.dumps({'command':command}).encode()
    request=Request(CONFIG['url']+('/observe' if body is None else '/submit'),body,{'Content-Type':'application/json'})
    with urlopen(request,timeout=10) as response:print(response.read().decode())
    raise SystemExit(0)
if command == 'observe':
    print(json.dumps({'done': STATE.exists(), 'kind': CONFIG['kind'], 'workdir': CONFIG['workdir']}))
elif command == 'submit' or command.startswith('submit '):
    if CONFIG['kind'] == 'intercode-ctf' and len(command.split()) != 2:
        raise SystemExit('Use submit followed by one flag token.')
    if not STATE.exists():
        STATE.write_text(json.dumps({'command': command}))
    print(json.dumps({'done': True, 'submitted': True}))
else:
    result = subprocess.run(command, shell=True, executable='/bin/bash', cwd=CONFIG['workdir'])
    sys.exit(result.returncode)
