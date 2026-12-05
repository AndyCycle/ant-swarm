"""Render completed measured tables into the existing methodology report."""

from .further_suite import OUTPUT, ROOT, cases
from .summarize_further import ARMS, origins, read, requests, summarize, usage
from .usable_agents import write_json

BENCHES = ("infiagent-dabench", "bigcodebench-hard", "bird-sql-mini-dev", "alfworld", "scienceworld", "appworld")
LABELS = {"ant-signals": "Ant Swarm", "loopx-matched": "LoopX＋共同执行器", "mini-swe-native": "mini-SWE-agent",
          "aider": "Aider（静态＋交互适配）", "codex-multi": "Codex 主代理＋两名子代理"}
DOMAINS = ("数据分析", "代码", "SQL", "ALFWorld", "ScienceWorld", "AppWorld")


def render():
    data = summarize()
    assert not data["missing_new"]
    assert read(OUTPUT / "audit.json")["new_trials"] == 117
    catalog = cases()
    lines = ["## 完整评分", "", "主表为整题通过数。每个领域六题，36题×五组组合均有评分，原始记录来源保留在 aggregate.json。", "",
             "| 配置 | 数据分析 | 代码 | SQL | ALFWorld | ScienceWorld | AppWorld | 合计 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for arm in ARMS:
        groups = data["core_composite"][arm]
        assert all(groups[b]["scored"] == 6 for b in BENCHES)
        values = [f"{groups[b]['resolved']}/6" for b in BENCHES]
        total = sum(groups[b]["resolved"] for b in BENCHES)
        lines.append("| " + LABELS[arm] + " | " + " | ".join(values) + f" | {total}/36（{total / 36:.1%}） |")
    lines.extend(["", "## 原四域逐项评分", "",
        "各列沿用各benchmark的原始单位，数据答案字段与代码测试分别计数；整题通过仍要求该题全部验收条件满足。", "",
        "| 配置 | 数据答案字段 | 原始代码测试 | SQL EX | ALFWorld目标 |",
        "| --- | ---: | ---: | ---: | ---: |"])
    for arm in ARMS:
        groups = data["core_composite"][arm]
        values = [f"{groups[b]['passed']}/{groups[b]['tests']}" for b in BENCHES[:4]]
        lines.append("| " + LABELS[arm] + " | " + " | ".join(values) + " |")
    lines.extend(["", "## 原24题：同模型、同执行器的直接对照", "",
        "墙钟为六题批次的候选运行时间，含框架和容器准备、模型、工具与协调操作，评分单独计时。每组最多三题并发。", "",
        "| 领域 | Ant通过 | LoopX通过 | Ant墙钟秒 | LoopX墙钟秒 | Ant请求 | LoopX请求 | Ant token | LoopX token | Ant估算元 | LoopX估算元 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"])
    pair_totals = {a: {"resolved": 0, "wall": 0.0, "logs": []} for a in ("ant-signals", "loopx-matched")}
    for benchmark, label in zip(BENCHES[:4], DOMAINS[:4]):
        values = []
        for arm in pair_totals:
            group = data["core_composite"][arm][benchmark]
            campaign = data["paired_controls"]["matched-" + benchmark + "-" + arm]
            total = pair_totals[arm]
            total["resolved"] += group["resolved"]
            total["wall"] += campaign["candidate_campaign_wall_seconds"]
            for name, case in catalog.items():
                if case["benchmark"] == benchmark and not name.startswith("legacy-"):
                    total["logs"].extend(requests(OUTPUT / arm / name))
            values.append((group, campaign))
        left, right = values
        x, y = left[0]["api"], right[0]["api"]
        lines.append(f"| {label} | {left[0]['resolved']}/6 | {right[0]['resolved']}/6 | "
                     f"{left[1]['candidate_campaign_wall_seconds']:.2f} | {right[1]['candidate_campaign_wall_seconds']:.2f} | "
                     f"{x['requests']} | {y['requests']} | {x['usage']['total_tokens']:,} | {y['usage']['total_tokens']:,} | "
                     f"{x['estimated_yuan_known_usage']:.6f} | {y['estimated_yuan_known_usage']:.6f} |")
    x, y = [usage(pair_totals[a]["logs"]) for a in pair_totals]
    lines.append(f"| 24题合计 | {pair_totals['ant-signals']['resolved']}/24（{pair_totals['ant-signals']['resolved'] / 24:.1%}） | "
                 f"{pair_totals['loopx-matched']['resolved']}/24（{pair_totals['loopx-matched']['resolved'] / 24:.1%}） | "
                 f"{pair_totals['ant-signals']['wall']:.2f} | {pair_totals['loopx-matched']['wall']:.2f} | "
                 f"{x['requests']} | {y['requests']} | {x['usage']['total_tokens']:,} | {y['usage']['total_tokens']:,} | "
                 f"{x['estimated_yuan_known_usage']:.6f} | {y['estimated_yuan_known_usage']:.6f} |")
    lines.extend(["", "## 新领域原始指标", "",
        "| 配置 | ScienceWorld完整完成 | 原始裁剪平均分/100 | AppWorld TGC | AppWorld原始断言 |",
        "| --- | ---: | ---: | ---: | ---: |"])
    for arm in ARMS:
        sci, app = [data["core_composite"][arm][b] for b in BENCHES[4:]]
        lines.append(f"| {LABELS[arm]} | {sci['resolved']}/6 | {sci['original_clipped_mean_score']:.2f} | "
                     f"{app['resolved']}/6 | {app['passed']}/{app['tests']} |")
    lines.extend(["", "## 36题模型用量", "",
        "本表汇总核心36题的实际请求日志，包含明确标注的旧结果复用。缓存和峰谷时段沿用各次请求的实际记录；"
        "Aider旧静态18题与新增交互18题分属两种接入。Codex供应商token与费用未导出。", "",
        "| 配置 | 请求 | 输入token | 输出token | 总token | 估算元 | 缺失usage请求 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for arm in ARMS:
        if arm == "codex-multi":
            lines.append(f"| {LABELS[arm]} | 未导出 | 未导出 | 未导出 | 未导出 | 未导出 | 未导出 |")
            continue
        logs = [row for name, case in catalog.items() if not name.startswith("legacy-")
                for row in requests(origins(arm, name, case))]
        measured = usage(logs)
        tokens = measured["usage"]
        lines.append(f"| {LABELS[arm]} | {measured['requests']} | {tokens['prompt_tokens']:,} | "
                     f"{tokens['completion_tokens']:,} | {tokens['total_tokens']:,} | "
                     f"{measured['estimated_yuan_known_usage']:.6f} | {measured['requests_without_usage']} |")
    lines.extend(["", "## 新领域批次耗时与用量", "",
        "每个领域六题。Ant与LoopX最多三题并发，mini和Aider逐题运行；批次墙钟反映当前配置的完成时间。"
        "模型秒数是请求耗时之和，并发时会超过批次墙钟。Codex的环境预先建立、会话执行方式不同，"
        "其逐题起止时间保存在episode.json，不混入此批次计时表。", "",
        "| 领域 | 配置 | 通过 | 候选批次秒 | 模型累计秒 | token | 估算元 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |"])
    for benchmark, label in zip(BENCHES[4:], DOMAINS[4:]):
        for arm in ARMS[:-1]:
            campaign_arm = "aider-interactive" if arm == "aider" else arm
            campaign = data["campaigns"][f"matched-{benchmark}-{campaign_arm}"]
            group = data["core_composite"][arm][benchmark]
            measured = group["api"]
            lines.append(f"| {label} | {LABELS[arm]} | {group['resolved']}/6 | "
                         f"{campaign['candidate_campaign_wall_seconds']:.2f} | {measured['model_seconds_sum']:.2f} | "
                         f"{measured['usage']['total_tokens']:,} | {measured['estimated_yuan_known_usage']:.6f} |")
    lines.extend(["", "## Aider交互题补齐", "", "原24题中的六个ALFWorld场景：", "",
                  "| 场景 | Ant动作 | LoopX动作 | mini动作 | Aider通过/动作 | Codex动作 |",
                  "| --- | ---: | ---: | ---: | ---: | ---: |"])
    for index, label in enumerate(("普通放置", "灯光观察", "清洗", "加热", "冷却", "双物品"), 1):
        name = f"expanded-alfworld-{index}"
        grades = {a: read(origins(a, name, catalog[name]) / "grade.json") for a in ARMS}
        values = [str(grades[a]["steps"]) for a in ARMS]
        values[3] = f"{grades['aider']['reward']}/1，{grades['aider']['steps']}动作"
        lines.append("| " + label + " | " + " | ".join(values) + " |")
    lines.extend(["", "历史三道有动作菜单的ALFWorld题单列：", "", "| 题目 | Aider通过 | 实际动作 |", "| --- | ---: | ---: |"])
    for name, grade in data["legacy_aider"].items():
        lines.append(f"| {name} | {grade['reward']}/1 | {grade['steps']} |")
    billed = data["actual_new_deepseek_usage"]
    lines.extend(["", "## 本次新增实际DeepSeek用量", "",
        f"本次新增记录合计{billed['requests']}次请求、{billed['usage']['total_tokens']:,}个有记录token，"
        f"按实际请求时段估算{billed['estimated_yuan_known_usage']:.8f}元；"
        f"谷时{billed['offpeak_requests']}次、峰时{billed['peak_requests']}次。"
        f"{billed['requests_without_usage']}次请求未返回usage，单列保留。Codex模型用量和费用未导出。",
        "", "逐题表格见 [all36-case-metrics.csv](../runs/further-eval-20261202/all36-case-metrics.csv)。"
        "完整用量、耗时、错误及来源见 [aggregate.json](../runs/further-eval-20261202/aggregate.json)，"
        "预算、数据和共同协议核验见 [audit.json](../runs/further-eval-20261202/audit.json)。", ""])
    report = ROOT / "benchmarks/further-eval-results.md"
    text = report.read_text(encoding="utf-8")
    text = text.replace("当前为运行记录，候选尚在执行；最终分数以本目录输出的 `aggregate.json` 与逐题 `grade.json` 为准。",
                        "117份新增候选均已评分；结合明确标注来源的已有记录，完成36道核心任务的五框架对照。")
    first = text.index("<!-- results:start -->") + len("<!-- results:start -->")
    last = text.index("<!-- results:end -->")
    report.write_text(text[:first] + "\n\n" + "\n".join(lines) + "\n" + text[last:], encoding="utf-8")
    write_json(OUTPUT / "paired24-summary.json", {a: {"resolved": v["resolved"], "wall_seconds": round(v["wall"], 4),
                                                  "api": usage(v["logs"])} for a, v in pair_totals.items()})
    print("Rendered", report)


if __name__ == "__main__":
    render()
