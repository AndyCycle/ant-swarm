# Ant Swarm

Experimental LLM coordination through shared environmental signals, evidence and public checks.

Ant Swarm 是一个可接入自有 LLM 的协作实验库：程序检查共享环境，生成具体缺陷信号；worker 领取工作，把执行结果写入证据板，后续 worker 根据最新状态继续处理。核心库只依赖 Python 标准库，要求 Python 3.11+。

当前同题模式使用最多 **3 个独立 worker 会话**，每题默认共享 **36 次模型请求**。同题内的工作段和环境操作串行执行，每段最多 4 次请求；多个 worker 通过证据交接协作。当前版本未实现同题并发补丁合并。

## 五分钟运行

```bash
git clone https://github.com/AndyCycle/ant-swarm.git
cd ant-swarm
python -m pip install .
python -m examples.colony_demo --out runs/colony-demo
python -m ant_swarm logs runs/colony-demo --event handoff
```

该示例使用模拟模型，不需要 API key，也不调用外部 LLM。它将排行榜字段从 `score` 改为 `points`，公开检查随即标出 API、文档和榜单的字段不一致；多个 worker 根据这些信号逐项修复。新一次运行使用新的输出目录。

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
- **共享证据**保存命令、退出码、输出和环境操作版本。worker 的解释单独标记为 finding，引用证据也仍需验证。
- **独立会话**让 worker 保留各自历史，在领取时读取共享证据；长记录可通过 `get_evidence` 查询。
- **共享预算**按整题计数，3 个 worker 的总请求数受同一上限约束。
- **公开检查**在交接和交付时执行；失败会生成后续工作。检查通过只认证其声明的范围，最终成功由业务验收确定。

本仓库有两个接口，分别保留了两种实验范围：

| 接口 | 工作对象 | 执行方式 |
| --- | --- | --- |
| `Task` + `run()` | 版本化 JSON 产物与声明依赖 | 同轮模型请求并发，写回时拒绝旧版本提交 |
| `run_colony()` | 同一任务环境、工具操作、共享证据 | worker 串行交接短工作段，共享公开检查与调用预算 |

详细设计见 [架构说明](docs/architecture.md)。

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
python -m examples.llm_colony --container ant-task --instruction task.txt \
  --check 'python -m unittest discover -s tests' --out runs/my-task \
  --model deepseek-flash --no-thinking --workers 3 --max-calls 36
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

当前检查覆盖范围由调用者决定；无效的自建检查不能认证任务成功。不可恢复的环境失败终局仍会消耗剩余预算。更多范围说明见 [架构文档](docs/architecture.md)。

## 项目结构

```text
ant_swarm/           核心库与模型接口
examples/            模拟模型与真实 LLM 示例
docs/                架构、用法与公开评测摘要
tests/               无需 API key 的测试
benchmarks/          研究用接入与评分脚本，需额外数据和环境
```

代码采用 [MIT 许可证](LICENSE)。灵感与评测依赖归属见 [NOTICE](NOTICE.md)。
