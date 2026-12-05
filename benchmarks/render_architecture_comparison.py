"""Render the implemented agent configurations as editable SVG and PNG."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

HERE = Path(__file__).resolve().parent
FONT = Path("C:/Windows/Fonts/msyh.ttc")
font_manager.fontManager.addfont(FONT)
plt.rcParams.update({"font.family": font_manager.FontProperties(fname=FONT).get_name(),
                     "svg.fonttype": "none", "axes.unicode_minus": False})
INK = "#203047"
MUTED = "#596a7b"
LINE = "#8091a2"
BG = "#f6f8fb"


def canvas(width, height):
    fig, ax = plt.subplots(figsize=(width / 100, height / 100), dpi=100)
    fig.patch.set_facecolor(BG)
    ax.set(xlim=(0, width), ylim=(height, 0))
    ax.set_axis_off()
    fig.subplots_adjust(0, 0, 1, 1)
    return fig, ax


def text(ax, x, y, label, size=19, color=INK, weight="normal", ha="left"):
    ax.text(x, y, label, fontsize=size * .72, color=color, weight=weight,
            ha=ha, va="center", linespacing=1.5)


def box(ax, x, y, w, h, label="", color="white", edge="#d6dfe9", size=20, bold=False):
    patch = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=12",
                          linewidth=1.4, edgecolor=edge, facecolor=color)
    ax.add_patch(patch)
    if label:
        text(ax, x + w / 2, y + h / 2, label, size=size, ha="center",
             weight="bold" if bold else "normal")


def arrow(ax, start, end, dashed=False, color=LINE, radius=0):
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=16,
                 linewidth=1.7, color=color, linestyle=(0, (4, 3)) if dashed else "solid",
                 connectionstyle=f"arc3,rad={radius}", shrinkA=3, shrinkB=3))


def path(ax, points, color=LINE, dashed=False):
    xs, ys = zip(*points)
    ax.plot(xs, ys, color=color, lw=1.5, linestyle=(0, (4, 3)) if dashed else "solid")
    arrow(ax, points[-2], points[-1], dashed=dashed, color=color)


def lane(ax, y, height, title, tag, color, note):
    box(ax, 40, y, 1620, height, edge="#dce3eb")
    box(ax, 40, y, 8, height, color=color, edge=color)
    text(ax, 68, y + 31, title, size=25, weight="bold")
    text(ax, 1629, y + 31, tag, size=18, color=color, ha="right", weight="bold")
    text(ax, 68, y + height - 23, note, size=17, color=MUTED)


def save(fig, name):
    fig.savefig(HERE / f"{name}.svg", facecolor=BG)
    fig.savefig(HERE / f"{name}.png", dpi=140, facecolor=BG)
    plt.close(fig)


def overview():
    fig, ax = canvas(1700, 1460)
    text(ax, 48, 52, "当前 Agent 架构对照", size=42, weight="bold")
    text(ax, 48, 100, "按本项目实际接入绘制  ·  2026-12-02  ·  箭头表示任务、产物或反馈流", size=21, color=MUTED)

    y = 140
    green = "#207563"
    lane(ax, y, 235, "01  Ant Swarm", "共享环境协调 · 当前 MVP", green,
         "规则检查产生信号；程序负责领取。此轮三个 Worker 各解一道题，单题内部运行一个编码循环。")
    box(ax, 80, y + 75, 175, 70, "题目 / 待修产物")
    box(ax, 300, y + 65, 300, 90, "共享 World / SQLite\n产物 · 信号 · 版本 · 领取", color="#edf8f3", edge="#acd4c4")
    for i in range(3):
        box(ax, 660, y + 62 + i * 36, 220, 30, f"Worker {i + 1}  ·  LLM 编码", color="#f3faf6", edge="#cce2d5", size=17)
    box(ax, 950, y + 65, 245, 90, "提交检查\n读取版本一致才写回")
    box(ax, 1250, y + 65, 315, 90, "状态更新 → 重新检查\n完成信号消失 / 待修信号保留")
    for a, b in [((255, y+110),(300,y+110)),((600,y+110),(660,y+110)),
                 ((880,y+110),(950,y+110)),((1195,y+110),(1250,y+110))]:
        arrow(ax, a, b, color=green)
    path(ax, [(1410,y+157),(1410,y+183),(450,y+183),(450,y+157)], color=green, dashed=True)

    y = 395
    purple = "#7454a2"
    lane(ax, y, 220, "02  Loopx", "此前评测 · 自定义宿主接入", purple,
         "本项目接入了 Loopx 的直接 CLI 控制面；编码由自定义宿主执行。写范围重叠时，独占租约推迟后续执行。")
    nodes = [(80,180,"Goal / Todo"),(315,330,"控制面\n领取 · 写范围租约 · 配额准入"),
             (705,235,"宿主编码 Worker\nLLM + 工具"),(1000,235,"局部检查\ntodo complete"),
             (1290,275,"refresh-state\nquota spend-slot")]
    for x,w,label in nodes:
        box(ax,x,y+65,w,86,label,color="#f7f3fc" if x==315 else "white",edge="#d7c9eb" if x==315 else "#d6dfe9")
    for (x,w,_),(nx,_,_) in zip(nodes,nodes[1:]):
        arrow(ax,(x+w,y+108),(nx,y+108),color=purple)
    path(ax,[(1420,y+153),(1420,y+174),(480,y+174),(480,y+153)],color=purple,dashed=True)

    y = 635
    blue = "#366bb2"
    lane(ax,y,205,"03  mini-SWE-agent 2.4.6","单 Agent · 多轮终端操作",blue,
         "使用上游 DefaultAgent 与默认 mini.yaml；命令输出进入同一会话，驱动下一步观察、修改与自测。")
    nodes=[(80,230,"题面 + 会话历史"),(375,270,"DefaultAgent / LLM"),(720,190,"Bash 工具"),
           (980,280,"任务容器 / 代码"),(1330,235,"观察命令输出")]
    for x,w,label in nodes:
        box(ax,x,y+66,w,64,label,color="#f0f5fd" if x==375 else "white")
    for (x,w,_),(nx,_,_) in zip(nodes,nodes[1:]):
        arrow(ax,(x+w,y+98),(nx,y+98),color=blue)
    path(ax,[(1450,y+132),(1450,y+155),(510,y+155),(510,y+132)],color=blue,dashed=True)

    y = 860
    amber = "#a16c14"
    lane(ax,y,190,"04  Aider 0.86.2","Architect → Editor · 串行两阶段",amber,
         "本轮两个角色均使用同一个 DeepSeek Flash；在宿主目录编辑，结束后将产物复制到题目容器。")
    nodes=[(80,235,"题面 + 文件上下文"),(380,240,"Architect\n提出修改方案"),(690,240,"Editor\n应用代码修改"),
           (1000,250,"宿主工作目录"),(1320,245,"复制到容器 / 提交")]
    for x,w,label in nodes:
        box(ax,x,y+65,w,70,label,color="#fff7e8" if x in (380,690) else "white")
    for (x,w,_),(nx,_,_) in zip(nodes,nodes[1:]):
        arrow(ax,(x+w,y+100),(nx,y+100),color=amber)

    y = 1070
    coral = "#b55c4b"
    lane(ax,y,250,"05  Codex 子代理群","本轮配置 · 主代理 + 2 个新子代理",coral,
         "每题创建全新子代理。实施角色写源码，审查角色独立验证；主代理整合交付，三者共用该题容器。")
    box(ax,80,y+86,175,70,"同一道题")
    box(ax,320,y+71,260,100,"独立主代理\n分工 · 协调 · 整合",color="#fff2ed",edge="#e8c4ba")
    box(ax,665,y+60,345,58,"实施子代理\n源码修改 + 自测",size=19)
    box(ax,665,y+135,345,58,"审查子代理\n只读源码 + 独立测试",size=19)
    box(ax,1090,y+77,265,95,"同一题目容器\n源码 /app · 自测 /tmp")
    box(ax,1415,y+77,170,95,"主代理审阅\n整合 · 提交",size=19)
    arrow(ax,(255,y+121),(320,y+121),color=coral)
    arrow(ax,(580,y+101),(665,y+89),color=coral)
    arrow(ax,(580,y+145),(665,y+164),color=coral)
    arrow(ax,(1010,y+89),(1090,y+110),color=coral)
    arrow(ax,(1010,y+164),(1090,y+146),color=coral)
    arrow(ax,(1355,y+125),(1415,y+125),color=coral)
    path(ax,[(837,y+59),(837,y+46),(450,y+46),(450,y+69)],color=coral,dashed=True)

    text(ax,48,1360,"共同验收边界",size=23,weight="bold")
    text(ax,48,1394,"Agent 提交候选后，由评测器注入隐藏测试并写入评分；隐藏测试结果未回传给 Agent。",size=20,color=MUTED)
    text(ax,48,1428,"实线：任务与产物流    虚线：状态 / 观察 / 审查反馈    Loopx 采用此前批次接入，其余四组为最新公开编码评测配置。",size=18,color=MUTED)
    save(fig,"agent-architecture-current")


def ant_detail():
    fig,ax=canvas(1520,900)
    green="#207563"
    text(ax,45,48,"Ant Swarm：环境中的状态如何驱动协作",size=36,weight="bold")
    text(ax,45,92,"按 ant_swarm/world.py 与 runner.py 绘制；当前共享状态保存在一个进程内的 SQLite。",size=20,color=MUTED)
    box(ax,70,160,330,110,"① 当前产物与版本\nWorld / artifacts",color="#edf8f3",edge="#acd4c4",size=23)
    box(ax,475,160,390,110,"② 规则检查 Task.check\n生成目标、证据与读取依赖",size=22)
    box(ax,950,160,480,110,"③ 领取待修目标\n记录 claim + 读取版本快照",size=22)
    arrow(ax,(400,215),(475,215),color=green)
    arrow(ax,(865,215),(950,215),color=green)
    for i in range(3):
        x=200+i*420
        box(ax,x,360,285,95,f"④ Worker {i+1} / LLM\n处理领取目标",color="#f0f8f3",edge="#bcdcc9",size=22)
        arrow(ax,(1190,272),(x+142,360),color=green)
        arrow(ax,(x+142,455),(775,555),color=green)
    box(ax,515,555,520,105,"⑤ 校验返回内容与读取版本\n仅提交当前领取目标",size=24)
    box(ax,80,725,555,88,"版本一致：写回目标，版本加一，释放领取",color="#edf8f3",edge="#acd4c4",size=21)
    box(ax,845,725,585,88,"版本变化：记录 stale，释放领取，重新领取",color="#fff6e8",edge="#e8cf9f",size=21)
    arrow(ax,(665,660),(360,725),color=green)
    arrow(ax,(895,660),(1125,725),color="#a16c14")
    path(ax,[(80,770),(45,770),(45,215),(70,215)],color=green,dashed=True)
    path(ax,[(1430,770),(1470,770),(1470,215),(1430,215)],color="#a16c14",dashed=True)
    text(ax,755,495,"最多三个模型请求并发；同轮结果按领取顺序处理",size=19,color=MUTED,ha="center")
    text(ax,45,857,"信号是规则检查结果；当前未实现信息素浓度、学习式任务分解或 LLM 管理代理。事件记录写入 SQLite events。",size=18,color=MUTED)
    save(fig,"ant-swarm-current")


if __name__ == "__main__":
    overview()
    ant_detail()
    print("Rendered 2 SVG and 2 PNG architecture diagrams.")
