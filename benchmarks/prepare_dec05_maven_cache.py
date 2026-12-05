"""Warm public baseline Maven dependencies; no gold/test patches are loaded."""
import hashlib
import json
import secrets
from .dec05_suite import INPUTS,cases
from .usable_agents import docker,write_json


def main():
    name='swe-multilingual-javaparser__javaparser-4561'
    original=json.loads((INPUTS/'cases.json').read_text())[name]['image']
    directory=INPUTS/'maven-public-cache'
    directory.mkdir(parents=True,exist_ok=True)
    cache=directory/'repository'
    if not (directory/'warmup.json').exists():
        container='antswarm-dec05-maven-'+secrets.token_hex(6)
        docker('run','-d','--pull=never','--name',container,'--label','org.antswarm.eval=dec05',
               '--cpus=2','--memory=3072m','--entrypoint','sleep',original,'infinity')
        try:
            command='cd /testbed && ./mvnw clean install -B -pl javaparser-symbol-solver-testing -DskipTests -am && ./mvnw test -B -pl javaparser-symbol-solver-testing -Dtest=JavaSymbolSolverTest'
            result=docker('exec',container,'bash','-c',command,timeout=1000,check=False)
            (directory/'warmup.stdout.log').write_bytes(result.stdout)
            (directory/'warmup.stderr.log').write_bytes(result.stderr)
            assert result.returncode==0,result.stderr.decode()
            cache.mkdir(exist_ok=True)
            docker('cp',container+':/root/.m2/repository/.',str(cache),timeout=300)
            write_json(directory/'warmup.json',{'exit':0,'command':command,'base_image':original,
                       'private_patches_loaded':False,'scope':'public baseline source build and existing public test only'})
        finally:
            docker('rm','-f',container)
    (directory/'Dockerfile').write_text(f'FROM {original}\nCOPY repository/ /root/.m2/repository/\n')
    graded='antswarm-dec05-javaparser-grading-cache:20261205'
    built=docker('build','-t',graded,str(directory),timeout=600,check=False)
    (directory/'build-grading.log').write_bytes(built.stdout+built.stderr)
    assert built.returncode==0,built.stderr.decode()
    grade_id=docker('image','inspect','--format','{{.Id}}',graded).stdout.decode().strip()
    candidate=directory/'candidate'
    candidate.mkdir(exist_ok=True)
    (candidate/'Dockerfile').write_text(f"FROM {grade_id}\nRUN apt-get update && apt-get install -y --no-install-recommends python3 python-is-python3 && rm -rf /var/lib/apt/lists/*\nRUN sed -i '1{{/source \\/opt\\/miniconda3\\/etc\\/profile.d\\/conda.sh/d;}}' /root/.bashrc\n")
    tag='antswarm-dec05-javaparser-candidate-cache:20261205'
    built=docker('build','-t',tag,str(candidate),timeout=600,check=False)
    (directory/'build-candidate.log').write_bytes(built.stdout+built.stderr)
    assert built.returncode==0,built.stderr.decode()
    cid=docker('image','inspect','--format','{{.Id}}',tag).stdout.decode().strip()
    manifest={str(p.relative_to(cache)):{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in cache.rglob('*') if p.is_file()}
    write_json(directory/'cache-manifest.json',manifest)
    write_json(INPUTS/'grading-images.json',{name:{'image_id':grade_id,'base_image':original,'public_cache_manifest':str(directory/'cache-manifest.json')}})
    records=json.loads((INPUTS/'candidate-images.json').read_text())
    records[name]={'image_id':cid,'tag':tag,'base_image':grade_id,'original_image':original,
                   'changes':'Public Maven dependencies warmed from baseline source, Python bridge installed, broken root bash bootstrap removed; source checkout unchanged.'}
    write_json(INPUTS/'candidate-images.json',records)
    print('PUBLIC MAVEN CACHE IMAGES READY',flush=True)


if __name__=='__main__':main()
