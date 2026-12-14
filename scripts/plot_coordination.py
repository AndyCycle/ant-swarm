"""Render the paired evaluation with Matplotlib and a locally installed Chinese font."""

import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.ticker import MaxNLocator


NAMES = {
    "legacy": "旧版协作", "solo": "单 worker", "checks": "只共享检查",
    "notes": "操作记录加文字", "traces": "操作记录", "adaptive": "操作记录加续做",
}
LABELS = {
    "traces-legacy": "操作记录 vs 旧版协作",
    "traces-notes": "操作记录 vs 附带文字",
    "traces-checks": "操作记录 vs 只共享检查",
    "traces-solo": "操作记录 vs 单 worker",
    "adaptive-traces": "允许续做 vs 固定轮换",
}
INK = "#152D3D"
GRAY = "#496377"
LINE = "#DFE7EB"
TEAL = "#00756C"
COLORS = {a: {"legacy": "#526C80", "traces": TEAL, "adaptive": "#195B9D"}.get(a, "#8BA4B3") for a in NAMES}


def signed(value):
    return f"{value:+.1f}" if value else "0.0"


def render(panel, path, *, title, samples):
    available = {f.name for f in font_manager.fontManager.ttflist}
    font = next((f for f in ("Noto Sans CJK SC", "Source Han Sans CN", "Microsoft YaHei", "PingFang SC",
                              "SimHei") if f in available), None)
    if not font:
        raise RuntimeError("Install a Chinese font such as Noto Sans CJK SC before rendering")
    plt.rcParams.update({"font.family": font, "axes.unicode_minus": False, "text.color": INK,
                         "axes.labelcolor": INK, "xtick.color": GRAY, "ytick.color": INK})
    fig = plt.figure(figsize=(13, 9.4), facecolor="white")
    arms = panel["arms"]
    first = arms["legacy"]
    repeats = first["episodes"] // first["cases"]
    fig.text(.045, .945, title, size=20, weight="bold")
    fig.text(.045, .904, f"{first['cases']} 道题 × 每题 {repeats} 次    /    每组 {first['episodes']} 次独立评分"
             "    /    DeepSeek Flash，非思考模式，每题共享 36 次调用", color=GRAY, size=11)
    metrics = [
        ("通过率", lambda a: a["pass_rate"], lambda a: f"{a['pass_rate']:.1%}  ({a['resolved']}/{a['episodes']})"),
        ("每题用时（秒）", lambda a: a["mean_seconds"], lambda a: f"{a['mean_seconds']:.1f}"),
        ("每题 token（千）", lambda a: a["total_tokens"] / a["episodes"] / 1000,
         lambda a: f"{a['total_tokens'] / a['episodes'] / 1000:.1f}"),
        ("每题费用估算（元）", lambda a: a["estimated_yuan"] / a["episodes"],
         lambda a: f"{a['estimated_yuan'] / a['episodes']:.4f}"),
    ]
    for i, (heading, value, label) in enumerate(metrics):
        left, right = [(0.188, .418), (.443, .59), (.63, .765), (.812, .965)][i]
        ax = fig.add_axes([left, .558, right - left, .292])
        ax.set_title(heading, loc="left", size=11.5, weight="bold", color=INK, pad=8)
        ax.set_xlim(0, 1)
        ax.set_ylim(5.5, -.5)
        largest = 1 if i == 0 else max(value(v) for v in arms.values())
        width = .48 if i == 0 else .57
        for j, name in enumerate(NAMES):
            rec = arms[name]
            if i == 0:
                ax.text(-.045, j, NAMES[name], ha="right", va="center", size=11,
                        weight="bold" if name in ("traces", "adaptive") else "normal")
            ax.barh(j, width, height=.38, color="#F0F4F6")
            ax.barh(j, value(rec) / largest * width, height=.38, color=COLORS[name])
            ax.text(width + .045, j, label(rec), va="center", size=10.3)
        ax.axis("off")
    fig.add_artist(plt.Line2D([.045, .962], [.53, .53], transform=fig.transFigure, color=LINE))
    fig.text(.045, .473, "同题通过率差", weight="bold", size=15)
    fig.text(.208, .473, "前一组减后一组，单位为百分点。点为平均差，线为 95% 区间。", color=GRAY, size=10.8)
    ax = fig.add_axes([.294, .145, .442, .283])
    values = [panel["contrasts"][k]["paired_differences"]["resolved"] for k in LABELS]
    bound = max(5, max(abs(q) for row in values for q in row["interval95"]) * 1.14)
    ax.set_xlim(-bound, bound)
    ax.set_ylim(len(values) - .5, -.5)
    ax.axvline(0, color=INK, linewidth=1.1)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    ax.set_axisbelow(True)
    ax.grid(axis="x", color=LINE, linestyle="--", linewidth=.75)
    ax.set_yticks(range(len(LABELS)), list(LABELS.values()))
    ax.tick_params(axis="both", length=0, labelsize=10.7, pad=12)
    for spine in ax.spines.values():
        spine.set_visible(False)
    for i, v in enumerate(values):
        lo, hi = v["interval95"]
        center = v["mean_delta"]
        color = TEAL if i < 4 else "#195B9D"
        ax.plot([lo, hi], [i, i], lw=2, color=color, solid_capstyle="round")
        ax.scatter([center], [i], color=color, s=62, zorder=3, edgecolors="white", linewidth=.9)
        ax.text(1.065, i, f"{signed(center)}   [{signed(lo)}, {signed(hi)}]", transform=ax.get_yaxis_transform(),
                va="center", fontsize=10.8)
    fig.text(.045, .051, f"按领域分层，以任务为单位进行 {samples:,} 次配对重采样。用时包含公开检查，排除初始化和隐藏评分。费用据 API 用量估算。",
             color=GRAY, size=9.7)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--panel", choices=("development", "holdout", "holdout_1", "holdout_2"), default="holdout")
    parser.add_argument("--complete-only", action="store_true", help="Omit tasks with any provider interruption")
    args = parser.parse_args()
    data = json.loads(args.summary.read_text(encoding="utf-8"))
    panel = data["panels"][args.panel]
    title = {"development": "开发组对照", "holdout": "新实例复测 · 两轮均完整的题目",
             "holdout_1": "新实例复测 · 第一轮", "holdout_2": "新实例复测 · 第二轮"}[args.panel]
    if args.complete_only:
        panel = panel["without_provider_interruptions"]
        title += " · 六组完整配对的题目"
    render(panel, args.out, samples=data["bootstrap_samples"], title="Ant Swarm  /  " + title)
