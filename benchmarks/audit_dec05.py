"""Verify source freezes, model budgets, protocol and counted candidate coverage."""
import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime
from . import dec05_suite,further_suite
from .summarize_dec05 import ARMS
from .usable_agents import OUTPUT,ROOT,write_json


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions(payload):
    tools=list(payload.get('tools',[]))
    for row in payload.get('input',[]):
        if isinstance(row,dict) and row.get('type')=='tool_search_output':tools.extend(row['tools'])
    def visit(tool):
        yield tool
        for child in tool.get('tools',[]):yield from visit(child)
    return [node for tool in tools for node in visit(tool)]


def audit(partial=False):
    freezes={}
    for filename in ('codex36-protocol.json','new12-protocol.json'):
        path=OUTPUT/filename
        if not path.exists():
            assert partial,filename
            continue
        manifest=json.loads(path.read_text())
        differences=[p for p,digest in manifest['source_sha256'].items() if sha(ROOT/p)!=digest]
        assert not differences,(filename,differences)
        freezes[filename]={'passed':True,'files':len(manifest['source_sha256'])}
    old={n:c for n,c in further_suite.cases().items() if not n.startswith('legacy-')}
    new=dec05_suite.cases()
    expected=[('codex-deepseek',n) for n in old]+[(('aider-interactive' if a=='aider' else a),n) for a in ARMS for n in new]
    missing=[a+'/'+n for a,n in expected if not (OUTPUT/a/n/'grade.json').exists()]
    if not partial:assert not missing,missing
    profiles=Counter();tools=Counter();statuses=Counter();events=[];paid=0;budget_ended=[]
    for arm,name in [('codex-deepseek','setup-provider-smoke')]+expected:
        directory=OUTPUT/arm/name
        path=directory/'requests.jsonl'
        if not path.exists():
            assert not (directory/'grade.json').exists(),('scored candidate has no supplier request',arm,name)
            continue
        logs=[json.loads(line) for line in path.read_text().splitlines()]
        if (directory/'grade.json').exists():assert logs,(arm,name)
        assert len(logs)<=36,(arm,name)
        assert sorted(r['request'] for r in logs)==list(range(1,len(logs)+1)),(arm,name)
        for row in logs:
            paid+=1;statuses[str(row['status'])]+=1
            assert row['requested_model']=='deepseek-flash' and row['thinking']=='disabled' and row['max_output_tokens']==3072,row
            assert not row['peak'],row
            if row['usage'] is not None:
                assert row['usage'].get('reasoning_tokens') in (None,0),row
                assert row['usage']['completion_tokens']<=3072,row
            payload=json.loads((directory/f"request-{row['request']:02d}.json").read_text())
            assert payload['model']=='deepseek-flash'
            if row['protocol']=='responses':
                assert payload['reasoning']['effort']=='none' and payload['max_output_tokens']==3072
                defs=definitions(payload)
                assert not {'exec_command','shell','shell_command','apply_patch','view_image','browser','browser_use'}.intersection(t.get('name') for t in defs),(arm,name)
                assert not {'web_search','deepseek_web_search','deepseek_read_url'}.intersection(t['type'] for t in defs)
                tools.update(t.get('name',t['type']) for t in defs)
            else:
                assert payload['thinking']=={'type':'disabled'} and payload['max_tokens']==3072
            profiles[(arm,str(payload.get('temperature','omitted')),str(payload.get('top_p','omitted')))]+=1
            events.extend([(datetime.fromisoformat(row['requested_at_utc']),1),(datetime.fromisoformat(row['utc']),-1)])
        if (directory/'budget-denials.jsonl').exists():budget_ended.append(arm+'/'+name)
        if name in new and (directory/'grade.json').exists():
            state=json.loads((directory/'environment.json').read_text())
            protocol=json.loads((OUTPUT/'new12-protocol.json').read_text())
            assert state['image_id']==protocol['candidate_image_ids'][name]
            # The host visible copy is the exact material provided at initialization.
            if new[name]['benchmark']=='intercode-ctf':
                for asset in (dec05_suite.RESEARCH/'ctf-selected'/str(new[name]['task_id'])).iterdir():
                    assert sha(directory/'visible'/asset.name)==sha(asset)
    active=maximum=0
    for _,delta in sorted(events,key=lambda e:(e[0],e[1])):
        active+=delta;maximum=max(maximum,active)
    assert active==0 and maximum<=3,(active,maximum)
    for (arm,temperature,top_p),count in profiles.items():
        # Formal new-domain raw requests must omit sampling overrides in every arm.
        domain_paths=[OUTPUT/arm/n/'requests.jsonl' for n in new]
        if any(p.exists() for p in domain_paths):
            assert (temperature,top_p)==('omitted','omitted'),(arm,temperature,top_p)
    paired=[]
    for name in new:
        left,right=OUTPUT/'ant-signals'/name,OUTPUT/'loopx-matched'/name
        if not all((p/'grade.json').exists() for p in (left,right)):
            continue
        a=json.loads((left/'executor-protocol.json').read_text())
        b=json.loads((right/'executor-protocol.json').read_text())
        assert a==b,name
        assert json.loads((left/'request-01.json').read_text())==json.loads((right/'request-01.json').read_text()),name
        paired.append(name)
    if not partial:assert len(paired)==12
    result={'passed':not missing,'partial':partial,'expected_new_candidates':96,'scored_new_candidates':96-len(missing),
            'missing':missing,'source_freezes':freezes,'upstream_requests_including_smoke':paid,'status_counts':dict(statuses),
            'maximum_observed_upstream_concurrency':maximum,'sampling_profiles':[{'arm':a,'temperature':t,'top_p':p,'requests':n} for (a,t,p),n in profiles.items()],
            'ant_loopx_identical_initial_protocol_and_request_cases':paired,
            'native_tool_definitions':dict(tools),'local_budget_ended_cases':budget_ended,
            'new12_input_selection_sha256':sha(dec05_suite.RESEARCH/'selection.json'),
            'references':{p:json.loads((OUTPUT/p).read_text())['passed'] for p in ('reference-validation.json','candidate-preflight.json','ctf-recorder-validation.json') if (OUTPUT/p).exists()}}
    write_json(OUTPUT/('audit.partial.json' if partial else 'audit.json'),result)
    print(json.dumps({k:result[k] for k in ('passed','scored_new_candidates','upstream_requests_including_smoke','maximum_observed_upstream_concurrency','status_counts')}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--partial',action='store_true');audit(p.parse_args().partial)
