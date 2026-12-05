"""Original pinned SWE harness, original eval scripts/parsers and private data."""
import argparse
import json
import logging
import sys
from pathlib import Path
from .dec05_suite import RESEARCH, cases
from .usable_agents import docker as docker_cli, write_json


def run(name,directory,reference=None):
    import pyarrow.parquet as pq
    row = next(r for r in pq.read_table(RESEARCH / 'private-original/swe-multilingual-test.parquet').to_pylist()
               if r['instance_id'] == cases()[name]['task_id'])
    row['image'] = cases()[name].get('grading_image',cases()[name]['image'])
    from swebench.harness import run_evaluation as native
    from swebench.harness.utils import make_test_spec
    import docker
    client = docker.from_env()
    # Only container resource/network creation differs from the original runner.
    # The same policy is applied to no-patch, gold and all candidate grading.
    def create(spec,client,run_id,logger):
        return client.containers.create(image=spec.image,name='antswarm-dec05-score-'+run_id,
            command=['tail','-f','/dev/null'],detach=True,network_mode='none',mem_limit='3072m',nano_cpus=2_000_000_000,
            labels={'org.antswarm.eval':'dec05-grader'})
    native.create_container = create
    original_copy = native.copy_to_container
    def linux_text_copy(container,source,destination):
        # The upstream harness writes Linux shell/patch text using Windows newline defaults.
        # Preserve the script and patch content, correcting only transport newlines.
        if Path(source).name in ('eval.sh','patch.diff'):
            path=Path(source)
            path.write_bytes(path.read_bytes().replace(b'\r\n',b'\n'))
        return original_copy(container,source,destination)
    native.copy_to_container = linux_text_copy
    native.RUN_EVALUATION_LOG_DIR = directory / 'original-harness'
    patch = row['patch'] if reference == 'gold' else '' if reference == 'baseline' else (directory / 'candidate.patch').read_text()
    pred = {'instance_id':row['instance_id'],'model_name_or_path':reference or 'candidate','model_patch':patch}
    import secrets
    identity = secrets.token_hex(6)
    spec = make_test_spec(row)
    write_json(directory / 'private-test-spec.json',{'FAIL_TO_PASS':spec.FAIL_TO_PASS,'PASS_TO_PASS':spec.PASS_TO_PASS,
               'log_parser':spec.log_parser,'eval_type':spec.eval_type,'image':spec.image})
    scored = native.run_instance(spec,pred,client,identity,timeout=900,skip_patch=reference=='baseline')
    if scored is None:
        raise RuntimeError('Original harness returned no report; inspect original-harness logs')
    _, report = scored
    result = {'benchmark':'swe-bench-multilingual','task_id':row['instance_id'],'reward':int(report[row['instance_id']]['resolved']),
              'resolved':report[row['instance_id']]['resolved'],'original_report':report,'metric':'original-fail-to-pass-and-pass-to-pass',
              'reference':reference}
    write_json(directory / 'grade.json',result)
    print(json.dumps(result),flush=True)


if __name__ == '__main__':
    p=argparse.ArgumentParser();p.add_argument('--case',required=True);p.add_argument('--directory',type=Path,required=True);p.add_argument('--reference',choices=['gold','baseline'])
    a=p.parse_args();run(a.case,a.directory,a.reference)
