"""Combine explicitly sourced historical controls and fresh DeepSeek trials."""
import argparse
import csv
import io
import json
import os
import statistics
from collections import Counter
from datetime import UTC,datetime
from pathlib import Path
from . import dec05_suite,further_suite
from .summarize_further import usage,requests
from .usable_agents import OUTPUT,ROOT,write_json

ARMS=['ant-signals','loopx-matched','mini-swe-native','aider','codex-deepseek']
LABELS={'ant-signals':'Ant Swarm','loopx-matched':'LoopX','mini-swe-native':'mini-swe-agent','aider':'Aider','codex-deepseek':'Codex CLI + DeepSeek'}
OLD=ROOT/'runs/further-eval-20261202'


def rollup(rows):
    seconds=[r['native_episode_seconds'] for r in rows if r['native_episode_seconds'] is not None]
    case_walls=[r['case_wall_seconds'] for r in rows if r['case_wall_seconds'] is not None]
    logs=[record for r in rows for record in r['_requests']]
    return {'scored':len(rows),'resolved':sum(r['resolved'] for r in rows),'pass_rate':sum(r['resolved'] for r in rows)/len(rows) if rows else None,
            'mean_episode_seconds':statistics.mean(seconds) if seconds else None,'median_episode_seconds':statistics.median(seconds) if seconds else None,
            'episode_seconds_sum':sum(seconds),'episodes_with_timing':len(seconds),
            'mean_case_wall_seconds':statistics.mean(case_walls) if case_walls else None,
            'cases_with_wall_timing':len(case_walls),'api':usage(logs)}


def new_campaigns(arm):
    actual='aider-interactive' if arm=='aider' else arm
    reports={}
    for benchmark in ('intercode-ctf','swe-bench-multilingual'):
        path=OUTPUT/'campaigns'/('new-'+benchmark+'-'+actual)/'summary.json'
        if path.exists():reports[benchmark]=json.loads(path.read_text())
    complete=len(reports)==2
    return {'complete':complete,'domains':reports,
            'candidate_wall_seconds':sum(r['candidate_campaign_wall_seconds'] for r in reports.values()) if complete else None,
            'including_grade_wall_seconds':sum(r['including_grade_seconds'] for r in reports.values()) if complete else None}


def fresh_row(arm,name,case):
    actual='aider-interactive' if arm=='aider' else arm
    directory=OUTPUT/actual/name
    grade=json.loads((directory/'grade.json').read_text())
    episode=json.loads((directory/'episode.json').read_text())
    logs=requests(directory)
    api=usage(logs)
    return {'arm':arm,'benchmark':case['benchmark'],'case':name,'resolved':int(grade['reward']),
            'native_episode_seconds':episode['seconds'],'fixture_setup_seconds':episode.get('fixture_setup_seconds'),
            'case_wall_seconds':episode.get('case_wall_seconds'),'requests':api['requests'],
            'model_seconds_sum':api['model_seconds_sum'],'prompt_tokens':api['usage'].get('prompt_tokens',0),
            'completion_tokens':api['usage'].get('completion_tokens',0),'total_tokens':api['usage'].get('total_tokens',0),
            'estimated_yuan_known_usage':api['estimated_yuan_known_usage'],'requests_without_usage':api['requests_without_usage'],
            'source_directory':str(directory),'trial_date':'2026-12-05','_requests':logs}


def historical_rows():
    result=[]
    with (OLD/'all36-case-metrics.csv').open(encoding='utf-8-sig',newline='') as file:
        for r in csv.DictReader(file):
            if r['arm']=='codex-multi':continue
            directory=Path(r['source_directory'])
            row={k:r[k] for k in ('arm','benchmark','case','source_directory')}
            row.update(resolved=int(r['resolved']=='True'),trial_date='2026-12-02',_requests=requests(directory))
            for field in ('native_episode_seconds','case_wall_seconds','fixture_setup_seconds','model_seconds_sum','estimated_yuan_known_usage'):
                row[field]=float(r[field]) if r[field] else None
            for field in ('requests','prompt_tokens','completion_tokens','total_tokens','requests_without_usage'):
                row[field]=int(r[field]) if r[field] else 0
            result.append(row)
    assert len(result)==144
    return result


def summarize(partial=False):
    old={n:c for n,c in further_suite.cases().items() if not n.startswith('legacy-')}
    new=dec05_suite.cases()
    rows=historical_rows()
    missing=[]
    for arm,names in [('codex-deepseek',old),*((arm,new) for arm in ARMS)]:
        for name,case in names.items():
            actual='aider-interactive' if arm=='aider' else arm
            if not (OUTPUT/actual/name/'grade.json').exists():
                missing.append(actual+'/'+name)
            else:rows.append(fresh_row(arm,name,case))
    groups={}
    for arm in ARMS:
        selected=[r for r in rows if r['arm']==arm]
        groups[arm]={'all48':rollup(selected),'old36':rollup([r for r in selected if r['case'] in old]),
                     'new12':rollup([r for r in selected if r['case'] in new]),
                     'new12_campaigns':new_campaigns(arm),
                     'domains':{bench:rollup([r for r in selected if r['benchmark']==bench]) for bench in sorted({c['benchmark'] for c in {**old,**new}.values()})}}
    billed=[json.loads(line) for path in OUTPUT.glob('*/*/requests.jsonl') for line in path.read_text().splitlines()]
    result={'complete':not missing,'updated_at_utc':datetime.now(UTC).isoformat(),'expected_core_results':240,'scored_core_results':len(rows),
            'expected_new_candidates':96,'scored_new_candidates':len(rows)-144,'missing':missing,'groups':groups,
            'actual_new_api_usage_including_setup':usage(billed),'setup_api_usage':usage(requests(OUTPUT/'codex-deepseek/setup-provider-smoke')),
            'old_controls_reused':144,'old_controls_source':str(OLD/'all36-case-metrics.csv'),
            'pricing':{'currency':'CNY','per_million_cache_hit':0.02,'per_million_cache_miss':1,'per_million_output':4,
                       'source':'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/','snapshot_date':'2026-12-05'},
            'historical_gpt_codex':{'resolved':31,'scored':36,'date':'2026-12-02','source':str(OLD/'aggregate.json'),
                                    'new12_scored':0,'note':'Separate GPT model and current-session harness; excluded from five-DeepSeek-arm rankings.'}}
    write_json(OUTPUT/('aggregate.partial.json' if partial else 'aggregate.json'),result)
    print(json.dumps({a:{k:groups[a][k]['resolved'] for k in ('all48','old36','new12')} for a in ARMS}),flush=True)
    print('SCORED',len(rows),'MISSING',len(missing),flush=True)
    if partial:return
    assert not missing,missing
    public=[{k:v for k,v in row.items() if not k.startswith('_')} for row in rows]
    stream=io.StringIO(newline='')
    writer=csv.DictWriter(stream,fieldnames=list(public[0]));writer.writeheader();writer.writerows(public)
    (OUTPUT/'all48-case-metrics.csv').write_text(stream.getvalue(),encoding='utf-8-sig',newline='')
    lines=['# Codex 接入 DeepSeek 与新增两领域实测','',
           '本轮新增96次模型候选：Codex＋DeepSeek补测旧36题，五个DeepSeek框架各测新增12题。48题综合表复用144条2026-12-02对照结果；逐题CSV记录实际来源。','',
           '## 新增12题：同日实测','',
           '| 框架 | 通过数 | 通过率 | 全部候选生成秒 | 平均单题case墙钟秒 | token总量 | token费用估算（元） |','| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for a in ARMS:
        g=groups[a]['new12'];api=g['api']
        wall=groups[a]['new12_campaigns']['candidate_wall_seconds']
        lines.append(f"| {LABELS[a]} | {g['resolved']}/12 | {g['pass_rate']:.1%} | {wall:.2f} | {g['mean_case_wall_seconds']:.2f} | {api['usage']['total_tokens']:,} | {api['estimated_yuan_known_usage']:.6f} |")
    lines+=['','## 48题累计：含明确标注的旧对照','',
            '| 框架 | 通过数 | 通过率 | token总量 | token费用估算（元） |','| --- | ---: | ---: | ---: | ---: |']
    for a in ARMS:
        g=groups[a]['all48'];api=g['api']
        lines.append(f"| {LABELS[a]} | {g['resolved']}/48 | {g['pass_rate']:.1%} | {api['usage']['total_tokens']:,} | {api['estimated_yuan_known_usage']:.6f} |")
    lines+=['','## 按任务领域查看','', '| Benchmark | Ant | LoopX | mini-swe | Aider | Codex＋DS |','| --- | ---: | ---: | ---: | ---: | ---: |']
    for bench in sorted(groups[ARMS[0]]['domains']):
        lines.append('| '+bench+' | '+' | '.join(f"{groups[a]['domains'][bench]['resolved']}/{groups[a]['domains'][bench]['scored']}" for a in ARMS)+' |')
    actual=result['actual_new_api_usage_including_setup'];setup=result['setup_api_usage']
    lines+=['','## 本轮实际新增API用量','',
            f"本轮网关记录{actual['requests']}次供应商请求、{actual['usage']['total_tokens']:,}个token，已知用量费用估算{actual['estimated_yuan_known_usage']:.8f}元。该数值包含Codex补测旧36题、五框架新增12题和接入验证；不重复计入144条历史对照费用。",
            f"其中接入验证{setup['requests']}次请求，费用估算{setup['estimated_yuan_known_usage']:.8f}元，未计入正式通过率。高峰请求{actual['peak_requests']}次、空闲时段请求{actual['offpeak_requests']}次，供应商错误{actual['errors']}次，缺少usage的请求{actual['requests_without_usage']}次。"]
    lines+=['','## 解释指标和适用范围','',
            'CTF六题中Ant、LoopX、mini均通过6题，Aider和Codex＋DeepSeek均通过5题。Aider在67题提交了格式示例picoCTF{YOUR_ANSWER}，其controller未识别PDF后扫描了整个/app；Codex在86题达到36次模型预算，未提交正确flag。对应submission、controller和请求日志均保留，失败没有重采样。',
            '通过率按整题计算。SWE-bench使用固定官方运行器、原始测试脚本、日志解析和F2P/P2P判分；CTF采用原始get_reward方法，首次提交在容器外记录并固定。每题只保留首次模型尝试，失败和预算耗尽均计入分母。',
            '主时间列为新增两个领域的候选campaign墙钟之和，包含初始化、分派、模型和终端执行，涵盖LoopX控制面；隐藏评分独立计时。平均case墙钟含单题fixture，但LoopX题目外的协调另由campaign统计。原生episode起点随框架不同，保留为诊断字段。历史24题中mini缺少完整case墙钟、Aider静态18题同样缺少，因此48题累计表不合并平均时延；Aider旧BigCodeBench/302的原生计时也保留空值。',
            '费用由供应商usage与[官方人民币价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/)计算，按缓存命中、未命中和输出分别计价；它是已记录token费用估算。供应商未返回usage的请求单列，未将该请求费用宣称为零。实际峰谷请求数见aggregate中的api记录。',
            'Codex是固定0.174.0 CLI，原生Responses协议、计划及多代理工具保留，宿主文件执行工具关闭，经MCP调用共同Docker终端。Ant与LoopX继续共用终端worker；LoopX测量范围为原生Todo、租约、准入、结算控制面。Aider以原生architect/editor编写沙箱controller；新12题使用v2预算结束修正。',
            'Codex实际请求保留官方系统指令、工具和当前全局技能目录元数据，--ignore-rules不移除技能元数据；因此输入token与效果对应本次原生上下文配置。Ant/LoopX/Codex/Aider共用execute的GNU timeout，mini保留原生Docker客户端超时；新增12题均配置120秒命令目标与2CPU/3GiB容器，历史任务保持原配置。',
            '本轮每道题使用独立容器，Ant与LoopX没有在同一个仓库里并发改文件；其质量差值包含单次模型采样波动，任务分派和控制面耗时才是直接的协调测量。环境版本变化、旧版本提交拦截及同文件冲突恢复需要专门的协作任务检验。',
            '每框架每题36次总模型请求、每请求3072输出token、非思考；Codex主加最多两个子代理共用该预算并逐题执行。其他框架同时最多三题。mini原生agent的墙钟预算为900秒，Aider/Codex外层为900秒；matched worker在每次请求前检查900秒，运行中的请求和终端命令按各自超时结束。',
            '新12题均省略temperature/top_p采样覆盖，使用供应商默认；Aider通过原生use_temperature=False配置实现省略。旧36题保留原始配置，Aider当时使用其原生temperature=0。累计表同时保留这一配置差异，新的同日12题表承担本轮共同配置对照。',
            'CTF六题包含汇编推导、密码和PDF取证，未按难度或模型结果筛题。上游把91标为Binary Exploitation，实际任务是mod37解码，不能据此声称完成二进制利用。SWE六题覆盖C/C++/Go/Java/Rust/PHP。这些固定小样本结果用于本项目诊断，保留单次抽样与跨日期复用的限制。','',
            '## 复查证据','',
            '| Evidence | Finding | Path |','| --- | --- | --- |',
            '| 官方Codex接入和Responses文档、真实smoke | 原生DeepSeek接入已验证 | [接入研究](deepseek-codex-official-research.md) |',
            '| 预注册选择、固定数据和镜像 | 新12题在参考和模型之前固定 | [Benchmark研究](more-benchmarks-dec05-research.md) |',
            '| 每次请求与供应商usage、每题grade和episode | 通过、时延、token和费用可复算 | [原始运行目录](../runs/codex-deepseek-eval-20261205/) |',
            '| 240条来源明确的逐题记录 | 历史复用和新增尝试可区分 | [逐题CSV](../runs/codex-deepseek-eval-20261205/all48-case-metrics.csv) |',
            '| 原始参考两次通过与无补丁失败 | 新任务评分链路可用 | [参考验证](../runs/codex-deepseek-eval-20261205/reference-validation.json) |','',
            '复跑和日志说明见[运行指南](codex-deepseek-eval-guide.md)。']
    formatted=[]
    for index,line in enumerate(lines):
        formatted.append(line)
        if line and not line.startswith(('#','|')) and index+1<len(lines) and lines[index+1]:
            formatted.append('')
    report='\n'.join(formatted)+'\n'
    report=report.replace('../runs/codex-deepseek-eval-20261205/', '../'+OUTPUT.relative_to(ROOT).as_posix()+'/')
    (ROOT/'benchmarks/codex-deepseek-eval-results.md').write_text(report,encoding='utf-8')
    archive=report.replace('../'+OUTPUT.relative_to(ROOT).as_posix()+'/', './')
    for filename in ('deepseek-codex-official-research.md','more-benchmarks-dec05-research.md','codex-deepseek-eval-guide.md'):
        target=Path(os.path.relpath(ROOT/'benchmarks'/filename,OUTPUT)).as_posix()
        archive=archive.replace(']('+filename+')', ']('+target+')')
    (OUTPUT/'results.md').write_text(archive,encoding='utf-8')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--partial',action='store_true');summarize(p.parse_args().partial)
