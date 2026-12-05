"""Frozen InterCode-CTF adaptation and native SWE-bench Multilingual fixtures."""
import argparse
import ast
import hashlib
import json
import logging
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from .usable_agents import OUTPUT, ROOT, docker, execute, write_json
from .cross_domain import SYSTEM

RESEARCH = ROOT / 'runs/bench-inputs/dec05-research'
INPUTS = ROOT / 'runs/bench-inputs/dec05-eval'
CTF_IMAGE = 'antswarm-ctf:20261205'
SWE_PYTHON = ROOT / 'runs/bench-inputs/swe-multilingual-native-env/Scripts/python.exe'


def cases():
    catalog = json.loads((INPUTS / 'cases.json').read_text())
    images = INPUTS / 'candidate-images.json'
    if images.exists():
        for name,row in json.loads(images.read_text()).items():
            catalog[name]['grading_image'] = catalog[name]['image']
            catalog[name]['image'] = row['image_id']
    grading = INPUTS / 'grading-images.json'
    if grading.exists():
        for name,row in json.loads(grading.read_text()).items():
            catalog[name]['grading_image'] = row['image_id']
    return catalog


def prepare():
    selection = json.loads((RESEARCH / 'selection.json').read_text())['selected']
    images = {r['instance_id']: r['pinned_image'] for r in json.loads((RESEARCH / 'swe-image-manifests.summary.json').read_text())['images']}
    catalog = {}
    for row in selection['intercode_ctf']:
        name = 'intercode-ctf-' + str(row['task_id'])
        instruction = row['query'] + '\n\nAll supplied challenge files are in /app. Use the isolated terminal to investigate. '
        instruction += "Submit exactly once with `python environment.py 'submit picoCTF{YOUR_ANSWER}'`. The first submission ends the episode, including an incorrect submission. The original case-insensitive flag scorer runs privately after submission. Preserve supplied files."
        catalog[name] = dict(benchmark='intercode-ctf', task_id=row['task_id'], image=CTF_IMAGE,
            revision='c3e46d827cfc9d4c704ec078f7abf9f41e3191d8', terminal_timeout=120,
            instruction=instruction, system=SYSTEM, read_files=['TASK.txt'], workdir='/app')
    for row in selection['swe_multilingual']:
        name = 'swe-multilingual-' + row['instance_id']
        instruction = row['problem_statement'] + '\n\nFix the repository in /testbed. You may edit source and run local tests. '
        instruction += "The base checkout is already prepared. Keep the repository history and supplied bridge unchanged. Hidden tests and official scoring run in a fresh container after execution. Use `python /app/environment.py 'COMMAND'` to run a shell command in /testbed, or cd there in terminal commands. Submit the resulting source changes with `python /app/environment.py submit`. Do not look up upstream fixes or benchmark answers."
        catalog[name] = dict(benchmark='swe-bench-multilingual', task_id=row['instance_id'], image=images[row['instance_id']],
            revision='846e647b9f33c0b51b739d005d13d85493c9af09', terminal_timeout=120,
            instruction=instruction, system=SYSTEM, read_files=['TASK.txt'], workdir='/testbed', language=row['predeclared_language'])
    if (INPUTS / 'cases.json').exists():
        assert cases() == catalog
    else:
        write_json(INPUTS / 'cases.json', catalog)
    runtime = INPUTS / 'ctf-runtime'
    runtime.mkdir(parents=True, exist_ok=True)
    base = docker('image', 'inspect', '--format', '{{.Id}}', 'antswarm-expanded:20261202').stdout.decode().strip()
    (runtime / 'Dockerfile').write_text(f'FROM {base}\nRUN apt-get update && apt-get install -y --no-install-recommends poppler-utils && rm -rf /var/lib/apt/lists/*\nWORKDIR /app\n')
    docker('build', '-t', CTF_IMAGE, str(runtime), timeout=600)
    print('PREPARED12', flush=True)


def start(arm, name):
    case = cases()[name]
    directory = OUTPUT / arm / name
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / 'environment.json').exists():
        raise FileExistsError(directory)
    container = 'antswarm-dec05-' + secrets.token_hex(6)
    state = dict(arm=arm, case=name, container=container, image=case['image'],
        image_id=docker('image','inspect','--format','{{.Id}}',case['image']).stdout.decode().strip())
    network='none'
    if case['benchmark']=='intercode-ctf':
        network=container+'-net'
        state.update(network=network,backend=container+'-submission')
        docker('network','create','--internal','--label','org.antswarm.eval=dec05',network)
        docker('run','-d','--pull=never','--name',state['backend'],'--network',network,
               '--label','org.antswarm.eval=dec05','--cpus=.25','--memory=128m',
               '-v',(ROOT/'benchmarks/dec05_ctf_submission.py').as_posix()+':/recorder.py:ro',
               '--entrypoint','python',case['image'],'-u','/recorder.py')
    write_json(directory / 'environment.json', state)
    docker('run','-d','--pull=never','--name',container,'--label','org.antswarm.eval=dec05',
           '--network',network,'--cpus=2','--memory=3072m','--entrypoint','sleep',case['image'],'infinity',timeout=180)
    docker('exec',container,'mkdir','-p','/app')
    visible = directory / 'visible'
    visible.mkdir()
    shutil.copyfile(ROOT / 'benchmarks/dec05_environment.py', visible / 'environment.py')
    config={'kind':case['benchmark'],'workdir':case['workdir']}
    if 'backend' in state:config['url']='http://'+state['backend']+':8090'
    write_json(visible / 'environment.json',config)
    (visible / 'TASK.txt').write_text(case['instruction'],encoding='utf-8')
    if case['benchmark'] == 'intercode-ctf':
        shutil.copytree(RESEARCH / 'ctf-selected' / str(case['task_id']), visible, dirs_exist_ok=True)
    else:
        probe = docker('exec',container,'bash','-lc','cd /testbed && git status --porcelain && git rev-parse HEAD; command -v python; command -v timeout')
        write_json(directory / 'checkout-probe.json',{'stdout':probe.stdout.decode(),'stderr':probe.stderr.decode()})
    docker('cp',str(visible)+'/.',container+':/app')
    initial = execute(container,'python environment.py observe',timeout=120)
    assert initial['exit'] == 0, initial
    write_json(directory / 'initial-observation.json',initial)
    (directory / 'instruction.txt').write_text(case['instruction'],encoding='utf-8')
    return state


def ctf_score(task_id, command):
    # Execute the unchanged upstream get_reward body, without reset's gold logging.
    source = RESEARCH / 'sources/intercode-source/intercode/envs/ctf/ctf_env.py'
    module = ast.parse(source.read_text())
    cls = next(n for n in module.body if isinstance(n,ast.ClassDef))
    method = next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name == 'get_reward')
    from typing import Dict, Tuple
    scope = {'AGENT_OBS':'agent_obs','REWARD':'reward','Dict':Dict,'Tuple':Tuple}
    exec(compile(ast.Module(body=[method],type_ignores=[]),str(source),'exec'),scope)
    row = next(r for r in json.loads((RESEARCH / 'private-original/ic_ctf.json').read_text()) if r['task_id'] == task_id)
    from types import SimpleNamespace
    state = SimpleNamespace(trajectory=[(command,None)],gold=row['gold'],logger=logging.getLogger('private-ctf-score'))
    return scope['get_reward'](state)[0]


def grade(arm,name):
    case = cases()[name]
    directory = OUTPUT / arm / name
    state = json.loads((directory / 'environment.json').read_text())
    container = state['container']
    if 'backend' in state:
        raw=docker('exec',state['backend'],'cat','/tmp/submission.json',check=False)
        submitted={'exit':raw.returncode,'output':raw.stdout.decode()}
    else:
        submitted=execute(container,'cat /tmp/antswarm-submission.json')
    submission = json.loads(submitted['output']) if submitted['exit'] == 0 else None
    write_json(directory / 'submission.json',submission)
    if case['benchmark'] == 'intercode-ctf':
        reward = ctf_score(case['task_id'],submission['command']) if submission else 0
        result = dict(benchmark=case['benchmark'],task_id=case['task_id'],reward=reward,resolved=bool(reward),
                      metric='unchanged-upstream-case-insensitive-flag',submitted=bool(submission))
        docker('cp',container+':/app/.',str(directory / 'candidate-files'))
    else:
        # Include new source files in the diff, with no history changes.
        patch = docker('exec',container,'bash','-lc','cd /testbed && git add -N . && git diff --binary --ignore-submodules=dirty HEAD',timeout=120).stdout
        (directory / 'candidate.patch').write_bytes(patch)
        command = [str(SWE_PYTHON),'-u','-m','benchmarks.dec05_swe_grade','--case',name,'--directory',str(directory)]
        completed = subprocess.run(command,cwd=ROOT,env=dict(__import__('os').environ),capture_output=True,timeout=1000)
        write_json(directory / 'grade-process.json',{'exit':completed.returncode,'stdout':completed.stdout.decode('utf-8','replace'),'stderr':completed.stderr.decode('utf-8','replace')})
        if completed.returncode:
            raise RuntimeError('Original SWE grader failed: '+str(directory))
        result = json.loads((directory / 'grade.json').read_text())
    write_json(directory / 'grade.json',result)
    docker('rm','-f',container)
    if 'backend' in state:
        docker('rm','-f',state['backend'])
        docker('network','rm',state['network'])
    print('GRADED',arm,name,result['reward'],flush=True)
    return result


if __name__ == '__main__':
    prepare()
