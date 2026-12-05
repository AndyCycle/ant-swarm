"""Export fresh metrics and paired ablations without mixing historical controls."""

import csv
import io
import json
import statistics
from collections import Counter
from datetime import UTC, datetime

from . import colony_suite
from .summarize_further import requests, usage
from .usable_agents import OUTPUT, ROOT, write_json

ARMS = ["ant-signals", "ant-checked", "ant-colony", "loopx-matched", "mini-swe-native"]
LABELS = {"ant-signals": "旧版 Ant", "ant-checked": "Ant 加强单体检查", "ant-colony": "Ant 同题协作",
          "loopx-matched": "Loopx", "mini-swe-native": "mini-SWE-agent"}


def rollup(rows):
    logs = [record for row in rows for record in row["_requests"]]
    walls = [row["case_wall_seconds"] for row in rows if row["case_wall_seconds"] is not None]
    return dict(scored=len(rows), resolved=sum(row["resolved"] for row in rows),
                pass_rate=sum(row["resolved"] for row in rows) / len(rows) if rows else None,
                mean_episode_seconds=statistics.mean(row["episode_seconds"] for row in rows) if rows else None,
                mean_case_wall_seconds=statistics.mean(walls) if walls else None,
                cases_with_wall_timing=len(walls),
                episode_seconds_sum=sum(row["episode_seconds"] for row in rows), api=usage(logs))


def summarize(partial=False):
    rows = []
    missing = []
    for arm in ARMS:
        for name, case in sorted(colony_suite.cases().items()):
            directory = OUTPUT / arm / name
            if not (directory / "grade.json").exists():
                missing.append(arm + "/" + name)
                continue
            grade = json.loads((directory / "grade.json").read_text())
            episode = json.loads((directory / "episode.json").read_text())
            logs = requests(directory)
            metrics = usage(logs)
            rows.append(dict(arm=arm, benchmark=case["benchmark"], case=name, resolved=int(grade["resolved"]),
                             episode_seconds=episode["seconds"], case_wall_seconds=episode["case_wall_seconds"],
                             requests=metrics["requests"], total_tokens=metrics["usage"].get("total_tokens", 0),
                             prompt_tokens=metrics["usage"].get("prompt_tokens", 0),
                             completion_tokens=metrics["usage"].get("completion_tokens", 0),
                             estimated_yuan=metrics["estimated_yuan_known_usage"],
                             status=episode.get("status"),
                             public_check_runs=episode.get("public_check_runs", 0), handoffs=episode.get("handoffs", 0),
                             source_directory=str(directory), _requests=logs))
    groups = {arm: rollup([row for row in rows if row["arm"] == arm]) for arm in ARMS}
    domains = {domain: {arm: rollup([row for row in rows if row["arm"] == arm and row["benchmark"] == domain])
                       for arm in ARMS} for domain in sorted({c["benchmark"] for c in colony_suite.cases().values()})}
    paired = {}
    for label, before, after in (("checks", "ant-signals", "ant-checked"),
                                  ("collaboration", "ant-checked", "ant-colony")):
        old = {row["case"]: row for row in rows if row["arm"] == before}
        new = {row["case"]: row for row in rows if row["arm"] == after}
        common = sorted(old.keys() & new.keys())
        gains = [n for n in common if not old[n]["resolved"] and new[n]["resolved"]]
        losses = [n for n in common if old[n]["resolved"] and not new[n]["resolved"]]
        paired[label] = dict(before=before, after=after, paired_cases=len(common), gained=gains, regressed=losses,
                             net_passes=len(gains) - len(losses),
                             pass_rate_delta_pp=100 * (len(gains) - len(losses)) / len(common) if common else None,
                             token_delta=sum(new[n]["total_tokens"] - old[n]["total_tokens"] for n in common),
                             yuan_delta=sum(new[n]["estimated_yuan"] - old[n]["estimated_yuan"] for n in common),
                             episode_seconds_delta=sum(new[n]["episode_seconds"] - old[n]["episode_seconds"] for n in common))
    campaigns = [json.loads(p.read_text()) for p in OUTPUT.glob("campaigns/*/summary.json")]
    if (OUTPUT / "fmt-recovery.json").exists():
        for campaign in campaigns:
            if campaign["arm"] == "ant-colony" and campaign["domain"] == "swe-bench-multilingual":
                campaign["candidate_campaign_wall_seconds"] = None
                campaign["grading_seconds"] = None
    for arm, group in groups.items():
        selected = [r for r in campaigns if r["arm"] == arm]
        group["candidate_campaign_wall_seconds"] = (sum(r["candidate_campaign_wall_seconds"] for r in selected)
                                                      if all(r["candidate_campaign_wall_seconds"] is not None for r in selected) else None)
        group["grading_seconds"] = (sum(r["grading_seconds"] for r in selected)
                                     if all(r["grading_seconds"] is not None for r in selected) else None)
        group["completed_domains"] = len(selected)
    logs = [record for path in OUTPUT.glob("*/*/requests.jsonl") for record in requests(path.parent)]
    result = dict(complete=not missing, updated_at_utc=datetime.now(UTC).isoformat(), expected_results=240,
                  scored_results=len(rows), historical_controls_reused=0, missing=missing,
                  groups=groups, domains=domains, paired_ablations=paired, actual_api_usage=usage(logs),
                  pricing=dict(currency="CNY", offpeak_per_million=dict(cache_hit=.02, cache_miss=1, output=4),
                               peak_multiplier=2, source="https://api-docs.deepseek.com/zh-cn/quick_start/pricing/",
                               verified_date="2026-12-05"))
    if (OUTPUT / "fmt-recovery.json").exists():
        excluded = "swe-multilingual-fmtlib__fmt-3272"
        result["sensitivity_without_recovered_case"] = dict(
            excluded_case=excluded,
            groups={arm: rollup([row for row in rows if row["arm"] == arm and row["case"] != excluded]) for arm in ARMS})
    write_json(OUTPUT / ("aggregate.partial.json" if partial else "aggregate.json"), result)
    if partial:
        return result
    assert not missing, missing
    assert len(rows) == 240
    stream = io.StringIO(newline="")
    public = [{k: v for k, v in row.items() if not k.startswith("_")} for row in rows]
    writer = csv.DictWriter(stream, fieldnames=list(public[0]))
    writer.writeheader()
    writer.writerows(public)
    (OUTPUT / "all48-case-metrics.csv").write_text(stream.getvalue(), encoding="utf-8-sig", newline="")
    lines = ["# 同题环境协作消融与框架横评", "", "2026-12-05 启动；48 题、8 个领域、5 组全部重新运行，每题一次，不复用旧对照。", "",
             "| 接入 | 通过 / 48 | 通过率 | 平均单题秒 | 候选批次墙钟秒 | token | 费用估算（元） |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for arm in ARMS:
        group = groups[arm]
        campaign_wall = f"{group['candidate_campaign_wall_seconds']:.2f}" if group["candidate_campaign_wall_seconds"] is not None else "记录不完整"
        lines.append(f"| {LABELS[arm]} | {group['resolved']}/48 | {group['pass_rate']:.1%} | {group['mean_episode_seconds']:.2f} | "
                     f"{campaign_wall} | {group['api']['usage']['total_tokens']:,} | "
                     f"{group['api']['estimated_yuan_known_usage']:.6f} |")
    lines += ["", "平均单题时间包含公开检查，排除容器启动和最终隐藏评分；逐题 CSV 另记含启动的 case 墙钟时间。候选批次墙钟包含原生控制面/子进程启动，按最多三个独立题并发，排除评分。检查工具不消耗模型请求，但消耗时间；其执行次数另行记录。费用依据实际缓存用量和请求时段估算，未读取账户账单。", "",
              "## 分领域", "", "| 领域 | 旧版 Ant | 加强单体检查 | 同题协作 | Loopx | mini-SWE-agent |", "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for domain, values in domains.items():
        lines.append("| " + domain + " | " + " | ".join(str(values[a]["resolved"]) + "/6" for a in ARMS) + " |")
    lines += ["", "## 配对消融", ""]
    for label, pair in paired.items():
        title = "加强单体检查" if label == "checks" else "引入题内协作"
        lines.append(f"- {title}：{len(pair['gained'])} 题由失败变通过，{len(pair['regressed'])} 题由通过变失败，净变化 {pair['net_passes']:+d} 题（{pair['pass_rate_delta_pp']:+.2f} 个百分点）；token 变化 {pair['token_delta']:+,}，费用变化 {pair['yuan_delta']:+.6f} 元。")
    if "sensitivity_without_recovered_case" in result:
        lines += ["", "## 排除恢复题的敏感性结果", "", "五组统一排除 fmt C++ 题，比较其余 47 题；此分析保留主表所有实际用量记录。", "",
                  "| 接入 | 通过 / 47 | 平均单题秒 | token | 费用估算（元） |", "| --- | ---: | ---: | ---: | ---: |"]
        for arm, group in result["sensitivity_without_recovered_case"]["groups"].items():
            lines.append(f"| {LABELS[arm]} | {group['resolved']}/47 | {group['mean_episode_seconds']:.2f} | "
                         f"{group['api']['usage']['total_tokens']:,} | {group['api']['estimated_yuan_known_usage']:.6f} |")
    lines += ["", "旧版与加强单体组比较的是新公开检查、证据工具和验证协议的整体收益；1 worker 与 3 worker 两组使用完全相同的工具和检查程序，差异为私有 worker 会话、领取、证据交接。三个 worker 在一题内轮流领取短工作段，环境操作串行；36 次请求是该题全部 worker 的总预算。", "",
              "以上是固定小样本的单次配对结果。任务、框架及模型输出的随机波动仍会影响成绩，尚未通过重复运行估计稳定收益。公开检查仅验证其声明的范围：语法/输出契约、公开状态和 worker 自建测试；隐藏正确性在最终独立评分端确定。", "",
              "本版的限制包括：同题工作段串行；检查覆盖范围由公开契约和自建测试决定；不可恢复的 ScienceWorld 失败终局仍会产生修复信号并消耗剩余预算。这些行为保留在本轮实测中，没有依据途中成绩重置任务或增加预算。", "",
              "接入修订：mini 的三道旧题在模型调用前因缺少 terminal_timeout 字段启动失败，随后统一为既有执行器的 60 秒默认值。失败启动日志和原协议保存在 setup-failures、protocol.v1.json、protocol-amendments.json。该修订不改变已运行组的实际超时与模型输入，没有重新抽取已生成的模型候选。", "",
              "工具协议修订：fmt 协作题首个响应漏传 get_evidence.ids，控制器中断后补齐输入校验，并从原请求、响应、终端证据与 SQLite 预算继续。原第 1 次请求和已执行命令保留，最多再用 35 次；其余两个同批候选保留。该题的主动执行时间连续累计，人工恢复暂停不计入；容器启动/case 墙钟及该组候选批次墙钟未完整记录，标为缺失。记录见 fmt-recovery.json 与协议修订文件。", "",
              "逐题结果：`all48-case-metrics.csv`；结构化指标和进退步题号：`aggregate.json`；每题 `events.jsonl`、`colony.sqlite3`、`requests.jsonl` 和 `grade.json` 可回放证据与判分。"]
    report = "\n".join(lines) + "\n"
    (OUTPUT / "results.md").write_text(report, encoding="utf-8")
    (ROOT / "benchmarks/colony-eval-results.md").write_text(report, encoding="utf-8")
    return result
