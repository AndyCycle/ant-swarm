"""Five DeepSeek frameworks on twelve preselected original-scored tasks."""
import argparse
import hashlib
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from time import perf_counter
from . import dec05_suite as suite, codex_deepseek, matched_executor_dec05, loopx_matched
from .usable_agents import OUTPUT, ROOT, docker, write_json

PYTHON = ROOT / 'runs/bench-inputs/mini-native-env/Scripts/python.exe'
AIDER = ROOT / 'runs/bench-inputs/aider-native-env/Scripts/python.exe'
ARMS = ['ant-signals','loopx-matched','mini-swe-native','aider-interactive','codex-deepseek']


def child(arm,name):
    from . import further_mini, aider_controller_dec05
    (further_mini.run if arm == 'mini-swe-native' else aider_controller_dec05.run)(name,suite=suite)


def invoke(arm,name):
    executable=AIDER if arm=='aider-interactive' else PYTHON
    log=OUTPUT / 'campaigns' / ('new-'+arm) / (name+'.log')
    log.parent.mkdir(parents=True,exist_ok=True)
    with log.open('w',encoding='utf-8') as stream:
        subprocess.run([str(executable),'-u','-m','benchmarks.run_new_domains_dec05','child','--arm',arm,'--case',name],
                       cwd=ROOT,env=dict(os.environ),stdout=stream,stderr=subprocess.STDOUT,check=True)


def main():
    # Preparation can proceed while old-task Codex candidates execute. Model phases never overlap.
    while True:
        reference=OUTPUT / 'reference-validation.json'
        progress=OUTPUT / 'codex36-progress.json'
        runtime = suite.INPUTS / 'candidate-images.json'
        preflight = OUTPUT / 'candidate-preflight.json'
        ctf = OUTPUT / 'ctf-recorder-validation.json'
        if reference.exists() and runtime.exists() and preflight.exists() and ctf.exists() and progress.exists() and json.loads(progress.read_text()).get('phase')=='complete':
            break
        time.sleep(15)
    assert json.loads(reference.read_text())['passed']
    codex_deepseek.BRIDGE_INSTRUCTIONS = codex_deepseek.BRIDGE_INSTRUCTIONS.replace(
        'All provided task files and project sources are there.',
        'Public bridge files are in /app; follow the task instructions for repository and data paths.')
    sources=['benchmarks/dec05_suite.py','benchmarks/dec05_environment.py','benchmarks/dec05_swe_grade.py','benchmarks/dec05_ctf_submission.py',
             'benchmarks/prepare_dec05_maven_cache.py',
             'benchmarks/matched_executor_dec05.py','benchmarks/loopx_matched.py','benchmarks/further_mini.py',
             'benchmarks/aider_controller_dec05.py','benchmarks/run_new_domains_dec05.py',
             'benchmarks/codex_deepseek.py','benchmarks/codex_mcp_terminal.py','benchmarks/dec05_gateway.py',
             'runs/bench-inputs/dec05-eval/cases.json','runs/bench-inputs/dec05-eval/candidate-images.json',
             'runs/bench-inputs/dec05-eval/grading-images.json','runs/bench-inputs/dec05-eval/maven-public-cache/cache-manifest.json',
             'runs/bench-inputs/dec05-research/selection.json','runs/bench-inputs/dec05-research/private-original/ic_ctf.json',
             'runs/bench-inputs/dec05-research/private-original/swe-multilingual-test.parquet']
    freeze={'utc':datetime.now(UTC).isoformat(),'cases':list(suite.cases()),'arms':ARMS,
            'requests_per_task':36,'max_output_tokens':3072,'reasoning':'none','max_workers':3,
            'sampling_parameters':'temperature and top_p omitted in every arm; provider defaults',
            'one_attempt':True,'candidate_network':'none for SWE; internal submission-recorder-only network for CTF','container_cpus':2,'container_memory_mib':3072,
            'wall_limit_seconds':900,'wall_limit_note':'Matched executor checks before each request; a running request/terminal may settle past900s.',
            'source_sha256':{p:hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in sources}}
    image_ids={image:docker('image','inspect','--format','{{.Id}}',image).stdout.decode().strip()
               for image in {c['image'] for c in suite.cases().values()}}
    freeze['candidate_image_ids']={n:image_ids[c['image']] for n,c in suite.cases().items()}
    path=OUTPUT / 'new12-protocol.json'
    if path.exists():
        assert json.loads(path.read_text())['source_sha256']==freeze['source_sha256']
    else:
        write_json(path,freeze)
    plan=[]
    for index,benchmark in enumerate(('intercode-ctf','swe-bench-multilingual')):
        names=sorted(n for n,c in suite.cases().items() if c['benchmark']==benchmark)
        arms=ARMS if index==0 else list(reversed(ARMS))
        plan.extend((a,names,benchmark) for a in arms)
    write_json(OUTPUT / 'new12-plan.json',plan)
    for index,(arm,names,benchmark) in enumerate(plan,1):
        summary=OUTPUT / 'campaigns' / ('new-'+benchmark+'-'+arm) / 'summary.json'
        if summary.exists():
            continue
        # Never rerun a partly started model cohort automatically.
        if any((OUTPUT / arm / n).exists() for n in names):
            raise FileExistsError((arm,names))
        write_json(OUTPUT / 'new12-progress.json',{'cohort':index,'total':len(plan),'arm':arm,'benchmark':benchmark,'utc':datetime.now(UTC).isoformat()})
        print('NEW COHORT',index,arm,benchmark,flush=True)
        started=perf_counter()
        if arm=='ant-signals':
            matched_executor_dec05.ant(names,suite=suite)
        elif arm=='loopx-matched':
            loopx_matched.run(names,suite=suite,label='dec05-'+benchmark,worker_function=matched_executor_dec05.episode)
        elif arm=='codex-deepseek':
            for name in names:
                codex_deepseek.run(name,suite=suite)
        else:
            with ThreadPoolExecutor(3) as pool:
                list(pool.map(lambda name:invoke(arm,name),names))
        candidate_seconds=perf_counter()-started
        grades={}
        for name in names:
            grades[name]=suite.grade(arm,name)
        write_json(summary,{'arm':arm,'cases':names,'candidate_campaign_wall_seconds':round(candidate_seconds,4),
                   'including_grade_seconds':round(perf_counter()-started,4),'resolved':sum(g['reward'] for g in grades.values()),'scored':len(grades)})
        print('NEW COHORT SCORED',arm,benchmark,sum(g['reward'] for g in grades.values()),flush=True)
    write_json(OUTPUT / 'new12-progress.json',{'phase':'complete','utc':datetime.now(UTC).isoformat()})


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['pipeline','child']);p.add_argument('--arm');p.add_argument('--case')
    a=p.parse_args();main() if a.mode=='pipeline' else child(a.arm,a.case)
