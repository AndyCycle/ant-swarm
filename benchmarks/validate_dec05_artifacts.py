"""Cross-check delivered tables against scored source files and local links."""
import csv
import json
import re
from pathlib import Path
from . import dec05_suite,further_suite
from .summarize_dec05 import ARMS
from .usable_agents import OUTPUT,ROOT,write_json


def main():
    aggregate=json.loads((OUTPUT/'aggregate.json').read_text())
    audit=json.loads((OUTPUT/'audit.json').read_text())
    assert aggregate['complete'] and audit['passed']
    catalog={**further_suite.cases(),**dec05_suite.cases()}
    expected={n for n in further_suite.cases() if not n.startswith('legacy-')}|set(dec05_suite.cases())
    with (OUTPUT/'all48-case-metrics.csv').open(encoding='utf-8-sig',newline='') as file:
        rows=list(csv.DictReader(file))
    assert len(rows)==240 and len({(r['arm'],r['case']) for r in rows})==240
    for row in rows:
        grade=json.loads((Path(row['source_directory'])/'grade.json').read_text())
        assert grade['task_id']==catalog[row['case']]['task_id'],row
        assert int(grade['reward'])==int(row['resolved']),row
    for arm in ARMS:
        selected=[r for r in rows if r['arm']==arm]
        assert {r['case'] for r in selected}==expected
        group=aggregate['groups'][arm]['all48']
        assert len(selected)==48 and sum(int(r['resolved']) for r in selected)==group['resolved']
        assert sum(int(r['total_tokens']) for r in selected)==group['api']['usage']['total_tokens']
        assert abs(sum(float(r['estimated_yuan_known_usage']) for r in selected)-group['api']['estimated_yuan_known_usage'])<1e-6
        assert aggregate['groups'][arm]['new12_campaigns']['complete']
    checked=0
    documents=[ROOT/'benchmarks'/name for name in ('codex-deepseek-eval-results.md','codex-deepseek-eval-guide.md')]+[OUTPUT/'results.md']
    for document in documents:
        for target in re.findall(r'\]\(([^)]+)\)',document.read_text(encoding='utf-8')):
            if '://' in target or target.startswith('#'):continue
            path=(document.parent/target.split('#')[0]).resolve()
            assert path.exists(),(document,target)
            checked+=1
    result={'passed':True,'core_rows':len(rows),'source_grades_checked':len(rows),'local_links_checked':checked,
            'fresh_model_candidates':96,'reused_controls':144,'same_case_sets':48,'frameworks':len(ARMS)}
    write_json(OUTPUT/'artifact-validation.json',result)
    print(json.dumps(result),flush=True)


if __name__=='__main__':main()
