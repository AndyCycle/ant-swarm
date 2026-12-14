"""Render the offline dispatch experiment, including one actual sequence of commits."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import Rectangle

NAMES = {"fixed": "固定分派", "signals": "开放领取", "ready": "等待直接输入",
         "all_inputs": "等待全部上游，发送正文", "watch": "等待全部上游，只跟踪版本"}
INK, GRAY, BLUE, GREEN = "#142D40", "#476679", "#245D94", "#00756C"
COLORS = dict(correct=GREEN, overwritten="#EBAC49", unfinished="#C34C48", stale="#7F699F")


def render(source, out):
    available = {f.name for f in font_manager.fontManager.ttflist}
    font = next(f for f in ("Noto Sans CJK SC", "Source Han Sans CN", "Microsoft YaHei", "PingFang SC",
                            "SimHei") if f in available)
    plt.rcParams.update({"font.family": font, "text.color": INK, "xtick.color": GRAY, "ytick.color": GRAY})
    totals = json.loads((source / "summary.json").read_text(encoding="utf-8"))["all"]["attempted"]
    with (source / "chain.csv").open(encoding="utf-8", newline="") as stream:
        chain = list(csv.DictReader(stream))
    fig = plt.figure(figsize=(14, 10.1), facecolor="white")
    fig.text(.052, .946, "Ant Swarm   /   并行领取如何减少返工", size=21, weight="bold")
    fig.text(.052, .906, "240 个依赖场景    ·    每组 3 个 worker，共享 36 次调用    ·    确定性本地构建，无模型推理",
             size=12, color=GRAY)
    table = fig.add_axes([.052, .565, .903, .298])
    table.set_xlim(0, 1)
    table.set_ylim(5.55, -.77)
    table.axis("off")
    for x, label in ((.005, "领取规则"), (.242, "通过场景"), (.595, "旧版本提交"), (.718, "重复写入"),
                     (.829, "总调用"), (.986, "输入正文（MB）")):
        table.text(x, -.36, label, size=11, weight="bold", ha="left" if x < .5 else "right", va="center")
    for i, (key, label) in enumerate(NAMES.items()):
        v = totals[key]
        y = i + .53
        color = GREEN if key == "watch" else BLUE if key == "all_inputs" else "#608397"
        table.axhline(i, color="#DFE7EB", lw=.9)
        table.text(.005, y, label, va="center", size=11.5, weight="bold" if key == "watch" else "normal")
        table.barh(y, .154, left=.242, color="#EBF0F3", height=.28)
        table.barh(y, .154 * v["passed"] / v["cases"], left=.242, color=color, height=.28)
        table.text(.41, y, f"{v['passed']}/{v['cases']}", va="center", size=11)
        for x, field in ((.595, "stale"), (.718, "rewrites"), (.829, "calls"), (.986, "input_bytes")):
            value = f"{v[field] / 1e6:.2f}" if field == "input_bytes" else f"{v[field]:,}"
            table.text(x, y, value, size=11.7, va="center", ha="right", color=color if key == "watch" else INK)
    fig.text(.052, .528, "局部更新实例    /    18 个串联产物，5 处源数据变动", weight="bold", size=15)
    fig.text(.052, .493, "横向从上游到下游，纵向按轮次推进。每格标记一次写入，空白表示本轮未处理该产物。",
             size=10.6, color=GRAY)
    labels = {"signals": "开放领取", "ready": "等待直接输入", "watch": "跟踪全部上游版本"}
    ticks = [1, 4, 7, 10, 13, 16, 18]
    for i, (key, label) in enumerate(labels.items()):
        actions = [r for r in chain if r["strategy"] == key]
        counts = Counter(r["result"] for r in actions)
        left = .064 + i * .315
        ax = fig.add_axes([left, .143, .249, .272])
        ax.set_xlim(.5, 18.5)
        ax.set_ylim(18.5, .5)
        ax.set_facecolor("#F1F5F7")
        ax.set_xticks(ticks)
        ax.set_yticks(ticks)
        ax.tick_params(labelsize=9, length=0, pad=4)
        for j in range(1, 18):
            ax.axvline(j + .5, color="white", lw=1)
            ax.axhline(j + .5, color="white", lw=1)
        for s in ax.spines.values():
            s.set_visible(False)
        for r in actions:
            x, y = int(r["position"]), int(r["round"])
            ax.add_patch(Rectangle((x - .43, y - .43), .86, .86, color=COLORS[r["result"]], lw=0, zorder=3))
        ax.set_title(f"{label}    {len(actions)} 次调用", size=11.6, weight="bold", loc="left", pad=12)
        note = f"最终正确 {counts['correct']}/18    ·    后续被覆盖 {counts['overwritten']} 次"
        fig.text(left, .088, note, size=10.3, color=GRAY)
    legend = [("correct", "保留且正确"), ("overwritten", "后来被覆盖"), ("unfinished", "保留但结果错误")]
    for i, (key, label) in enumerate(legend):
        x = .064 + .16 * i
        fig.add_artist(Rectangle((x, .032), .011, .015, transform=fig.transFigure, color=COLORS[key], lw=0))
        fig.text(x + .017, .032, label, size=10)
    fig.text(.946, .032, "场景 0-chain-18-partial   /   本例三组均无旧版本提交", size=9.4, color=GRAY, ha="right")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=145)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    render(args.source, args.out)
