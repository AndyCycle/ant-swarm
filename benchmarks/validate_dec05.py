"""Reference validation before any new-domain model candidate, at most3 jobs."""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor,as_completed
from . import dec05_suite as suite
from .usable_agents import OUTPUT, ROOT, write_json


def validate_case(name,case):
    if case['benchmark']=='intercode-ctf':
        proof=json.loads((OUTPUT/'ctf-recorder-validation.json').read_text())
        assert proof['passed'] and proof['results'][name]==[0,1,1],name
        return [0,1,1]
    result=[]
    native=case.get('grading_image',case['image']).startswith('registry-1.docker.io/')
    root=OUTPUT/'references'/('linux-newlines-v1' if native else 'maven-cache-v2')
    for trial,reference in enumerate(('baseline','gold','gold')):
        directory=root/name/(str(trial)+'-'+reference)
        existing=directory/'grade.json'
        if existing.exists():
            grade=json.loads(existing.read_text())
        else:
            directory.mkdir(parents=True,exist_ok=True)
            command=[str(suite.SWE_PYTHON),'-u','-m','benchmarks.dec05_swe_grade','--case',name,
                     '--directory',str(directory),'--reference',reference]
            with (directory/'console.log').open('a',encoding='utf-8') as log:
                subprocess.run(command,cwd=ROOT,env=dict(os.environ),stdout=log,stderr=subprocess.STDOUT,timeout=1000,check=True)
            grade=json.loads(existing.read_text())
        assert grade['reward']==int(reference=='gold'),(name,reference,grade)
        original=grade['original_report'][case['task_id']]
        assert original['patch_successfully_applied'] and not original['infra_failure'],original
        assert 'tests_status' in original,original
        result.append(grade['reward'])
        print('SWE REFERENCE',name,reference,grade['reward'],flush=True)
    return result


def main():
    report={}
    with ThreadPoolExecutor(3) as pool:
        futures={pool.submit(validate_case,n,c):n for n,c in suite.cases().items()}
        for future in as_completed(futures):
            report[futures[future]]=future.result()
            write_json(OUTPUT/'reference-progress.json',report)
    write_json(OUTPUT/'reference-validation.json',{'passed':True,'results':report,'maximum_reference_jobs':3})
    print('ALL12 NEW-DOMAIN REFERENCES VALIDATED',flush=True)


if __name__=='__main__':
    main()
