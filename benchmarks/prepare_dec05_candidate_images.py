"""Add the common Python terminal bridge runtime outside all six source trees."""
import json
from .dec05_suite import INPUTS
from .usable_agents import docker,write_json


def main():
    catalog=json.loads((INPUTS/'cases.json').read_text())
    records={}
    for name,case in catalog.items():
        if case['benchmark']!='swe-bench-multilingual': continue
        directory=INPUTS/'candidate-images'/name
        directory.mkdir(parents=True,exist_ok=True)
        text=f"FROM {case['image']}\nRUN apt-get update && apt-get install -y --no-install-recommends python3 python-is-python3 && rm -rf /var/lib/apt/lists/*\nRUN sed -i '1{{/source \\/opt\\/miniconda3\\/etc\\/profile.d\\/conda.sh/d;}}' /root/.bashrc\n"
        (directory/'Dockerfile').write_text(text)
        tag='antswarm-dec05-'+case['task_id'].replace('__','-').lower()+':20261205'
        print('BUILD CANDIDATE RUNTIME',name,flush=True)
        result=docker('build','-t',tag,str(directory),timeout=900,check=False)
        (directory/'build.stdout.log').write_bytes(result.stdout)
        (directory/'build.stderr.log').write_bytes(result.stderr)
        assert result.returncode==0,(name,result.stderr.decode())
        records[name]={'base_image':case['image'],'tag':tag,'image_id':docker('image','inspect','--format','{{.Id}}',tag).stdout.decode().strip(),
                       'changes':'Install Python3 bridge dependency and remove missing-conda bootstrap in root bashrc; repository unchanged.'}
    write_json(INPUTS/'candidate-images.json',records)
    print('ALL6 CANDIDATE RUNTIMES READY',flush=True)


if __name__=='__main__':main()
