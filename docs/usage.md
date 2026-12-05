# 安装、接入模型与查看日志

## 安装和离线验证

需要 Python 3.11+。在克隆后的项目根目录运行：

```bash
python -m pip install .
python -m unittest discover -s tests -v
python -m examples.colony_demo --out runs/colony-demo
python -m ant_swarm compare --out runs/json-demo
```

核心库和这两个示例只使用标准库。`examples.colony_demo` 模拟工具调用，演示同一任务中 schema 变更后产生检查失败、领取修复、共享证据和交付。`ant_swarm compare` 演示 JSON 产物的固定分派与开放领取。

每次选择新的输出目录；同题执行器会新建 SQLite 表，已有数据库会使创建操作报错。

## 运行完整的 LLM 示例

仓库提供一个故意使用旧 `score` 字段的任务，测试要求使用 `points` 排名。先准备专用容器，容器需要 Python、Bash 和 GNU timeout：

```bash
docker run -d --name ant-task --network none --cpus 2 --memory 1g python:3.12-slim sleep infinity
docker exec ant-task mkdir -p /app
docker cp examples/task/. ant-task:/app
docker exec -w /app ant-task python -m unittest discover -s tests
```

最后一条命令在修复前应失败，因为源码仍读取旧字段。随后设置当前进程的 API key。

PowerShell 7 的掩码输入：

```powershell
$env:DEEPSEEK_API_KEY = Read-Host 'DeepSeek API key' -MaskInput
```

Bash 的掩码输入：

```bash
read -rsp 'DeepSeek API key: ' DEEPSEEK_API_KEY
export DEEPSEEK_API_KEY
printf '\n'
```

运行真实模型：

```bash
python -m examples.llm_colony --container ant-task --instruction examples/task/instruction.txt --check 'python -m unittest discover -s tests' --out runs/llm-task --model deepseek-flash --no-thinking --workers 3 --max-calls 36
```

示例会把模型生成的命令交给指定容器，公共检查在该容器当前状态上执行。任务、数据和检查由调用者控制，建议使用专用任务容器。检查应可重复执行；业务正确性取决于测试覆盖。

结束后验证并导出自己的改动，再删除专用容器：

```bash
docker exec -w /app ant-task python -m unittest discover -s tests
docker cp ant-task:/app/leaderboard.py runs/leaderboard-fixed.py
docker rm -f ant-task
```

PowerShell 用 `Remove-Item Env:DEEPSEEK_API_KEY` 清除当前进程变量；Bash 用 `unset DEEPSEEK_API_KEY`。源码不会将认证头写入日志。模型看到的任务和工具输出会进入日志，`runs/` 已由 Git 忽略。

## 换用自己的模型

兼容 Chat Completions 且支持工具调用的服务可指定：

```bash
python -m examples.llm_colony --help
```

配置 `--base-url`、`--model`、`--key-env`，其余任务参数保持不变。`--no-thinking` 仅控制 DeepSeek 的 `thinking.type=disabled`，其他提供方按其接口决定是否传入。

自定义客户端实现 `generate(messages, *, tools, tool_choice) -> Reply`。`Reply.tool_calls` 使用 Chat Completions 的 `id/type/function` 结构，`usage` 可提供实际 token 用量。HTTP 实现见 [`CompatibleModel`](../ant_swarm/models.py)。每次 `generate` 计为一次请求，自定义客户端内部重试也会产生费用；本项目自带适配器没有自动重试。

## 接入执行器和检查

下面通过模拟环境演示公共入口，可在项目根目录直接运行：

```python
from pathlib import Path
from ant_swarm import run_colony
from examples.colony_demo import LeaderboardEnvironment, MockColonyModel

environment = LeaderboardEnvironment()
report = run_colony(
    "Migrate the leaderboard to points.", MockColonyModel(),
    environment.execute, environment.check, Path("runs/my-colony-api"),
    workers=3, max_calls=36, quantum=4, wall_seconds=900,
)
print(report)
```

| 参数 | 要求 |
| --- | --- |
| `instruction` | 完整任务和可见约束 |
| `model` | 支持上述 `generate` 接口 |
| `execute(command)` | 返回 `{"exit": int, "output": str}` |
| `check()` | 返回含 `name`、`status` 的记录列表；状态为 pass、fail、unknown |
| `output_dir` | 保存 SQLite 和事件的新目录 |
| `workers` | 1 至 3；每个 worker 保留独立历史 |
| `max_calls` | 整题全部 worker 的共享请求上限，默认 36 |
| `quantum` | 单个工作段最多请求数，默认 4 |
| `wall_seconds` | 请求前检查的主动运行时间上限，默认 900 |

检查记录还可包含 `command`、`exit`、`output`，帮助后续 worker 定位问题。隐藏答案留在独立验收端。模型自己的 `finding` 与检查命令执行结果分别保存。

## 日志与结果状态

```bash
python -m ant_swarm logs runs/colony-demo
python -m ant_swarm logs runs/colony-demo --event claimed
python -m ant_swarm logs runs/colony-demo --event evidence
python -m ant_swarm logs runs/colony-demo --event handoff
python -m ant_swarm logs runs/colony-demo --event run_finished
```

| 文件 | 内容 |
| --- | --- |
| `events.jsonl` | 按顺序记录领取、回复、证据、交接、交付请求 |
| `colony.sqlite3` | state、evidence、signals、claims 四张表 |
| `colony-summary.json` | 总调用、各 worker 调用、交接次数、最终检查、时间 |

`candidate_delivered` 表示当前没有公开失败并完成候选交付；`call_budget_exhausted` 或 `wall_time_exhausted` 表示相应上限到达；`model_error` 表示提供方请求失败。无论状态如何，最终业务正确性由单独验收确定。

数据库证据的 revision 表示环境操作顺序。同题日志使用写入顺序，并未对每个事件附加 UTC 字段；JSON 原型的 `world.sqlite3` 事件另有 UTC 时间戳。

原 JSON 接口使用 `Task(artifacts, editable, check, migration)` 与 `run()`，要求模型返回目标 JSON 的替换对象，依赖读取通过 `Signal.reads` 声明。示例源码见 [`leaderboard.py`](../ant_swarm/leaderboard.py)，版本检查见 [`world.py`](../ant_swarm/world.py)。
