"""Check original reward and first-submission immutability, without model calls."""
import json
import shlex
from . import dec05_suite as suite
from .usable_agents import OUTPUT,execute,write_json


def main():
    rows=json.loads((suite.RESEARCH/'private-original/ic_ctf.json').read_text())
    results={}
    for name,case in suite.cases().items():
        if case['benchmark']!='intercode-ctf':continue
        gold=next(r['gold'] for r in rows if r['task_id']==case['task_id'])
        results[name]=[]
        for trial in ('wrong-then-correct','gold-1','gold-2'):
            arm='reference-ctf-recorder-'+trial
            path=OUTPUT/arm/name/'grade.json'
            if path.exists():
                grade=json.loads(path.read_text())
            else:
                state=suite.start(arm,name)
                commands=(['WRONG_REFERENCE_VALUE',gold] if trial=='wrong-then-correct' else [gold])
                for flag in commands:
                    result=execute(state['container'],'python environment.py '+shlex.quote('submit '+flag))
                    assert result['exit']==0,result
                    assert json.loads(result['output'])['done']
                grade=suite.grade(arm,name)
            assert grade['reward']==int(trial!='wrong-then-correct'),grade
            results[name].append(grade['reward'])
    write_json(OUTPUT/'ctf-recorder-validation.json',{'passed':True,'results':results})
    print('ALL6 PRIVATE FIRST-SUBMISSION RECORDERS VERIFIED',flush=True)


if __name__=='__main__':main()
