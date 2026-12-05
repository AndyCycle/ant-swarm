"""Check public bridge and exact source checkout without model calls."""
import hashlib
import json
from . import dec05_suite as suite
from .usable_agents import OUTPUT,docker,execute,write_json


def main():
    selected=json.loads((suite.RESEARCH/'selection.json').read_text())['selected']['swe_multilingual']
    expected={r['instance_id']:r['base_commit'] for r in selected}
    results={}
    for name,case in suite.cases().items():
        if case['benchmark']!='swe-bench-multilingual':continue
        directory=OUTPUT/'fixture-validation-v2'/name
        if (directory/'preflight.json').exists():
            prior=json.loads((directory/'preflight.json').read_text())
            if prior['image_id']==case['image']:
                results[name]=prior
                continue
        directory=OUTPUT/'fixture-validation-v3'/name
        state=suite.start('fixture-validation-v3',name)
        try:
            observation=json.loads((directory/'initial-observation.json').read_text())
            assert json.loads(observation['output'])=={'done':False,'kind':case['benchmark'],'workdir':'/testbed'}
            probe=execute(state['container'],'cd /testbed && git rev-parse HEAD && git status --porcelain')
            assert probe['exit']==0 and probe['output'].splitlines()[0]==expected[case['task_id']],probe
            results[name]={'passed':True,'probe':probe,'image_id':state['image_id'],
                           'provided_files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (directory/'visible').iterdir()}}
            write_json(directory/'preflight.json',results[name])
        finally:
            docker('rm','-f',state['container'])
    write_json(OUTPUT/'candidate-preflight.json',{'passed':True,'results':results})
    print('ALL6 BRIDGES AND CHECKOUTS VERIFIED',flush=True)


if __name__=='__main__':main()
