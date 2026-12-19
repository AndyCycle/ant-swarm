# Ant Swarm

Experimental LLM coordination through shared environmental signals, evidence and public checks.

Ant Swarm 是一个可接入自有 LLM 的协作实验库：程序检查共享环境，生成具体缺陷信号；worker 领取工作，把执行结果写入证据板，后续 worker 根据最新状态继续处理。核心库只依赖 Python 标准库，要求 Python 3.11+。

同一任务最多使用 **3 个独立 worker 会话**，默认共享 **36 次模型请求**。每段工作默认最多 4 次请求，环境操作串行执行。可选择让 worker 通过行动痕迹交接，模型只需执行操作、读取证据和验证结果，无须给下一位 worker 写报告。

## 桌面应用与多群编排

在 [Desktop 构建记录](https://github.com/AndyCycle/ant-swarm/actions/workflows/desktop.yml) 下载 Windows 或 Apple Silicon macOS 应用包。完整解压后双击打开，无需命令行。首次运行提供一个四群分支与汇合示例。双击群可调整成员，点击「上游产物」选择连线共享的内容。

![多群编排界面与供应商标识](docs/flow.png)

[桌面使用说明和通信对照实验](docs/orchestration.md)记录了平台要求、按需读取、共享预算、可见范围与六次真实下游测试。默认使用离线演示，图中是切换模型后的配置示例。

## 可视化编队工作台

群间编排新增「动态成本」「路径信息素」「自主调度」三个实验选项。[24 题同预算对照](docs/evaluation/routing/README.md)中，完整方案与固定多群均通过 18 题，前者使用的 token 减少 25.45%。单体启用相同的提前结束规则后也通过 18 题，用量更低。[路由与裁决接口](docs/orchestration.md#动态路由与自主调度)说明两个运行场景的区别。

在仓库根目录运行 `python -m ant_swarm.studio`。浏览器会打开本机工作台，首次启动自动完成一次离线演示。可在「模型接入」配置连接，在「编队成员」为 1 至 3 个 worker 独立指定供应商和模型。演示无需密钥，真实任务和连接测试会使用对应账户的额度。

![Ant Swarm Studio 离线演示](docs/studio.png)

[工作台使用、供应商配置与验证范围](docs/studio.md)包括本地推理、Codex CLI、OpenAI、Claude、Gemini、国内模型和海外推理平台。工作台支持排行榜模拟和自定义文本交付，外部执行环境继续通过 Python 接口接入。

## 五分钟运行

```bash
git clone https://github.com/AndyCycle/ant-swarm.git
cd ant-swarm
python -m pip install .
python -m examples.colony_demo --out runs/colony-demo
python -m ant_swarm logs runs/colony-demo --event handoff
```

示例默认使用 `traces` 和模拟模型，无须密钥。它将排行榜字段从 `score` 改为 `points`，随后分别修复 API、文档和榜单。为逐步展示信号变化，每次操作后都运行检查。4 次操作加 1 次交付，共 5 次模拟调用。重复运行时请选择新目录。

另一个离线示例比较原型中的固定分派和开放信号领取，并注入依赖变更：

```bash
python -m ant_swarm compare --out runs/leaderboard-demo
python -m ant_swarm logs runs/leaderboard-demo/signals --event stale
python -m unittest discover -s tests -v
```

## 架构思路

借鉴 stigmergy 的环境协作思路，代码、工具观察和公开检查承担协调信息的载体。缺陷被写成可检查的工作，worker 的行动改变环境，下一轮检查再决定需要做什么。

```mermaid
flowchart LR
    S[同一任务的代码与环境] --> C[公开检查]
    C --> Q[缺陷信号]
    Q --> W[worker 领取短工作段]
    W --> S
    W --> E[共享证据板与版本]
    E --> W
    C -->|允许交付| D[候选结果]
    D --> G[独立业务验收或隐藏评分]
```

- **环境信号**来自检查失败或命令错误，携带可追溯证据。
- **共享证据**保存命令、退出码、输出和环境操作版本。新版给接手者看当前检查与近期操作，保留按 ID 回读原记录的能力。
- **独立会话**让 worker 保留各自历史，在领取时读取共享证据；长记录可通过 `get_evidence` 查询。
- **共享预算**按整题计数，3 个 worker 的总请求数受同一上限约束。
- **公开检查**在交接和交付时执行；失败会生成后续工作。检查通过只认证其声明的范围，最终成功由业务验收确定。

本仓库有两个接口，分别保留了两种实验范围：

| 接口 | 工作对象 | 执行方式 |
| --- | --- | --- |
| `Task` + `run()` | 版本化 JSON 产物与声明依赖 | 同轮模型请求并发，写回时拒绝旧版本提交 |
| `run_colony()` | 同一任务环境、工具操作、共享证据 | worker 串行交接短工作段，共享公开检查与调用预算 |

Python 单文件任务交付后，可以选用 [`run_feedback()`](docs/usage.md#可执行检查交接)。检查会话根据公开题面生成行为测试。环境在两份干净的初稿上运行测试，两次都失败才申请修复。接手者读取测试和执行结果，测试通过才采用新代码。该扩展需要从整题预算中预留两次请求，默认关闭。

在 [GPT-6.1-Sol 的 23 题交接实验](docs/evaluation/signals/README.md)中，按连续失败触发修复的回放比每题修复少调用 13 次，token 减少 10.34%，交付代码相同。与直接交付初稿相比，整题通过数持平，额外检查增加了开销。

进一步的[信号可信度消融](docs/evaluation/trust/README.md)比较了原文核对、独立测试和跨版本强化衰减。在同一批 23 道修订任务中，补齐公开规格并首次修订后通过 14 题，等预算单 Agent 和集群都保持 14 题。严格筛选会漏掉真实错误，[`run_trust`](docs/usage.md#两份证据与版本记录) 为可选实验接口。

### 并行更新多个产物

当任务能列出每个产物的输入时，`run(..., strategy="ready")` 会先等待上游修复，再开放下游领取。用 `Signal.reads` 指定 worker 要看的内容，用 `Signal.watches` 指定只需等待和核对版本的产物。两个独立目标可以同时动手。如果可领取的目标多于空位，`strategy="demand"` 会优先选择被更多待修复目标依赖的上游。参见[字段迁移示例](examples/field_dependencies.py)和[并发实验](docs/evaluation/dependencies/README.md)。

```bash
python -m examples.field_dependencies --out runs/field-dependencies
python -m ant_swarm logs runs/field-dependencies/watch --event ready
```

### 选择同题协作方式

| `run_colony` 的 `coordination` 参数 | 跨 worker 传递什么 | 什么时候交接 |
| --- | --- | --- |
| `legacy`，库默认 | 最近 24 条记录，含可选文字报告 | 工作段结束或模型主动交接 |
| `traces` | 当前检查、近期外部操作、所领信号的证据 | 固定工作段结束或交付受阻 |
| `adaptive` | 与 `traces` 相同 | 最后动作成功且未检测到停滞时，允许原 worker 续做一段 |

三种模式都保留各自的私有模型对话。后两种模式移除了专门发布文字报告的工具。命令和环境输出仍可包含文本。详见[架构说明](docs/architecture.md)和[六组对照结果](docs/evaluation/coordination/README.md)。

要观察同一 worker 如何沿用原操作编号，同时获得新检查结果，可以用下面的离线示例。日志中的 `keep` 对应本次沿用的证据编号。Python 接口使用 `coordination="adaptive", evidence_format="records"`。

```bash
python -m examples.colony_demo --coordination adaptive --evidence-format records --out runs/records-demo
python -m ant_swarm logs runs/records-demo --event evidence_view
```

## 接入自己的 LLM

`CompatibleModel` 支持 Chat Completions 兼容接口。同题模型需要支持工具调用；自定义适配器实现 `generate(messages, tools=..., tool_choice=...)`，返回 `Reply`。

```python
import os
from pathlib import Path
from ant_swarm import CompatibleModel, run_colony

model = CompatibleModel(
    "https://api.deepseek.com", "deepseek-flash",
    api_key=os.environ["DEEPSEEK_API_KEY"],
    max_tokens=3072, timeout=100, no_thinking=True,
)
# execute(command) -> {"exit": int, "output": str}
# check() -> [{"name": str, "status": "pass" | "fail" | "unknown", ...}]
# Supply these callbacks for your own environment; see the complete Docker example below.
```

完整可运行入口为 [examples/llm_colony.py](examples/llm_colony.py)。它连接已有 Docker 任务容器，读取任务文件并执行你指定的公开检查：

```bash
python -m examples.llm_colony --container ant-task --instruction examples/task/instruction.txt \
  --check 'python -m unittest discover -s tests' --out runs/my-task \
  --model deepseek-flash --no-thinking --workers 3 --max-calls 36 --coordination traces
```

运行前在当前进程环境设置 `DEEPSEEK_API_KEY`。容器准备、掩码输入、其他模型适配以及检查接口见 [使用指南](docs/usage.md)。`--no-thinking` 是 DeepSeek 参数，接入其他提供方时按其接口选择。

## 查看运行日志

```bash
python -m ant_swarm logs runs/colony-demo
python -m ant_swarm logs runs/colony-demo --event claimed
python -m ant_swarm logs runs/colony-demo --event handoff
```

同题日志包括 `events.jsonl`、`colony.sqlite3` 和 `colony-summary.json`。模型返回 usage 时，每次回复的 token 用量记入事件。JSON 原型另外生成 `world.sqlite3`、`summary.json`；两种日志格式由同一命令读取。

## 实测与限制

### 2026-12-15 · 用 Codex 中的 GPT-6.1-Sol 驱动 Ant Swarm

在同一批 42 道新题上，`adaptive` 接 DeepSeek Flash 通过 27 题，接 GPT-6.1-Sol 通过 30 题。GPT 的平均耗时为 73.08 秒，DeepSeek 为 24.54 秒。模型与调用入口同时改变，6 胜、3 负、33 平，未能证明稳定领先。GPT 的 12 道代码题提前交接后，有 10 道实际使用多个会话，仍然只通过原来的 3 道。

[完整报告与逐题数据](docs/evaluation/coordination/resumed/README.md)同时列出 DeepSeek 六组续跑后的 672 份评分。GPT 试验独立统计，没有填入 DeepSeek 缺失的第二轮结果。[Codex 接入方法](docs/usage.md#用-codex-提供下一步动作)。

### 2026-12-14 · 并发调度与信息量

使用确定性本地程序更新依赖图，每个场景 3 个 worker、共享 36 次调用。开放领取完成 144/240，等待直接输入完成 226/240，跟踪全部上游版本完成 240/240。最后一组与传入全部上游正文的对照逐场景比较，领取顺序和最终产物一致，发送给 worker 的输入正文减少 46.3%。[五组实验和逐轮图](docs/evaluation/dependencies/README.md)展示了局部更新为何造成返工。

另在 160 个场景中，[按当前下游等待数量选择工作](docs/evaluation/dependencies/demand.md)将总轮数从 1,314 降到 1,236，调用数与输入量不变。在这批样本之外，专门构造的长链与多分支竞争场景多用了一轮。两项实验只测调度，模型推理能力和真实耗时需要单独评估。

### 2026-12-14 · 交接方式实验

在 ScienceWorld 与 AppWorld 六组均完整运行的 9 道题上，旧版和允许续做的 `adaptive` 都通过 5 题。后者平均耗时从 39.21 秒降至 23.75 秒，总 token 减少 62.5%，估算费用减少 44.5%。固定轮换的 `traces` 通过 5 题，额外附带文字的对照通过 6 题。这批数据支持降低开销，尚未证明去掉文字能提高通过率。模型服务在开发组中途返回 HTTP 402，计划中的独立复测尚未运行。

另一项实验用新容器重放了 35 条到达终局后仍有调用的轨迹。只保留到首次确认终局的操作，35 条的最终公开状态及独立评分都与原始记录一致。所有模式现均接受可信检查给出的 `closed=True`。采用 `traces` 或 `adaptive` 时还可开启 `pack_evidence=True`，优先向接手者提供完整的近期操作。见[逐题指标、对照区间与复现命令](docs/evaluation/coordination/README.md)。

### 2026-12-05 · 五种架构对照

2026-12-05 的固定子集包括 8 个领域、48 道题；五组各运行一次，共 240 份新评分。配置为 DeepSeek Flash、非思考模式、每题最多 36 次请求，单次输出上限 3072 token。

| 接入 | 通过 | 平均解题循环秒 | 总 token | Token 费用估算（元） |
| --- | ---: | ---: | ---: | ---: |
| 旧版 Ant，整题领取 | 36/48 | 37.60 | 6,392,139 | 0.778923 |
| Ant，加强单体检查 | 38/48 | 63.01 | 18,744,463 | 2.202901 |
| Ant，同题协作 | 35/48 | 47.44 | 9,624,927 | 2.227443 |
| Loopx，指定接入 | 35/48 | 29.04 | 6,549,215 | 0.833052 |
| mini-SWE-agent | 38/48 | 39.00 | 7,660,057 | 1.027750 |

同题协作在 SWE-bench 多语言子集为 5/6，其余组为 4/6；整体通过率仍低于加强单体检查组。45/48 题实际由多个 worker 参与。结果显示这版轮换策略的取舍，尚未通过重复运行估计稳定收益。

平均解题循环时间包含公开检查，排除初始化和最终隐藏评分。一道 C++ 题发生工具参数中断后从原轨迹继续，预算未重置；人工恢复暂停排除，缺失墙钟计时不作补值。仓库同时提供五组统一排除该题的 47 题结果。

[完整评测说明与逐题数据](docs/evaluation/README.md)记录分领域结果、配对进退步、计费、恢复过程和来源。原始轨迹、数据库、第三方数据与镜像缓存保留在本地，未放入 Git。

这份历史评测使用 `legacy` 策略。新版可由调用者通过 `closed=True` 告知框架环境已不可逆地结束。公开检查的覆盖范围和独立验收仍由调用者决定。

## 项目结构

```text
ant_swarm/           核心库与模型接口
examples/            模拟模型与真实 LLM 示例
docs/                架构、用法与公开评测摘要
tests/               无需 API key 的测试
benchmarks/          研究用接入与评分脚本，需额外数据和环境
```

代码采用 [MIT 许可证](LICENSE)。灵感与评测依赖归属见 [NOTICE](NOTICE.md)。
