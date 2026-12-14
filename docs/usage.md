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

同题示例默认使用 `traces`。下列命令可以对照旧版和允许续做的版本。

```bash
python -m examples.colony_demo --coordination legacy --out runs/demo-legacy
python -m examples.colony_demo --coordination adaptive --out runs/demo-adaptive
python -m ant_swarm logs runs/demo-adaptive --event routing
```

排行榜模拟模型会在旧版的每次操作后主动写一份交接说明，因此旧版用 9 次调用，新版用 5 次。为让每次字段变化都能触发领取，新版示例将 `quantum` 设为 1。这个演示只说明接口行为，真实模型的效果需看同预算对照。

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
python -m examples.llm_colony --container ant-task --instruction examples/task/instruction.txt --check 'python -m unittest discover -s tests' --out runs/llm-task --model deepseek-flash --no-thinking --workers 3 --max-calls 36 --coordination traces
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
    workers=3, max_calls=36, quantum=1, wall_seconds=900, coordination="traces",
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
| `coordination` | `legacy` 保持旧接口行为，`traces` 共享行动记录，`adaptive` 额外允许一次续做 |
| `evidence_format` | 默认为 `json`。在 traces 和 adaptive 中可选 `records`，用固定字段表示操作，同一 worker 续做时引用未变的记录 |
| `pack_evidence` | 默认关闭。开启后在 traces 和 adaptive 的原预览字节数内优先补全近期操作 |
| `count_tokens` | 可选的本地函数，输入为一次领取的完整正文字符串，输出为 token 数。与 `pack_evidence=True` 配合使用 |
| `max_calls` | 整题全部 worker 的共享请求上限，默认 36 |
| `quantum` | 单个工作段最多请求数，默认 4 |
| `wall_seconds` | 请求前检查的主动运行时间上限，默认 900 |

检查记录还可包含字符串 `command`、整数 `exit`、字符串 `output`，帮助后续 worker 定位问题。隐藏答案留在独立验收端。只有旧版允许模型发布 `finding`，原有的 `resume` 参数也只适用于旧版历史。

对一次性环境，若公开状态表明后续操作已经无法改变结果，调用方可返回类似 `{"name": "episode", "status": "unknown", "closed": true}` 的检查记录。使用 Python 字典时布尔值写作 `True`。三种策略都会在下一次执行该检查时停止，不再分配调用。请仅由可信检查设置这个字段。一次普通的命令失败或测试通过都不足以表明环境已关闭。

### 观察同一个 worker 如何复用操作

在仓库根目录运行以下命令，无需 API 密钥。

```bash
python -m examples.colony_demo --coordination adaptive --evidence-format records --out runs/records-demo
python -m ant_swarm logs runs/records-demo --event routing
python -m ant_swarm logs runs/records-demo --event evidence_view
```

最后一次续做的 `keep` 包含 `[1, 5, 9]`，表示沿用上一段的三条操作。当前检查会重新发送。`bytes` 只计算这一次新领取的正文。保留的上一段仍计入模型上下文。[回放数据](evaluation/coordination/README.md)分别列出新领取与累计输入。JSON 默认格式仍适合直接解析整条消息的旧适配器。

### 让接手者直接看到更多完整结果

命令行示例可在 `--coordination traces` 或 `--coordination adaptive` 后加 `--pack-evidence`。默认按 UTF-8 字节计算空间，优先把已经截断的近期操作补全，保留当前信号的证据和所有原本完整的字段。旧记录的部分预览会缩短。完整入库内容仍可按 ID 回读。

若还要限制每条领取消息的 token 数，可向 Python 接口传入本地分词函数。以下例子使用 [DeepSeek 官方离线分词器](https://api-docs.deepseek.com/zh-cn/quick_start/token_usage/)。把压缩包中的 `tokenizer.json` 放在 `runs/tokenizer.json`，在当前 Python 环境安装可选包 `tokenizers`。代码只加载分词器数据。

```python
from tokenizers import Tokenizer
from ant_swarm import run_colony
from examples.colony_demo import LeaderboardEnvironment, MockColonyModel

tokenizer = Tokenizer.from_file("runs/tokenizer.json")
env = LeaderboardEnvironment()
report = run_colony(
    "Migrate the leaderboard to points.", MockColonyModel(), env.execute, env.check,
    "runs/token-limited-demo", workers=3, quantum=1, coordination="traces",
    pack_evidence=True,
    count_tokens=lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids),
)
print(report["status"], report["calls"])
```

这个上限只比较本次领取的两个视图，模型的私有历史、工具定义和输出仍计入请求。模型账单以服务端 usage 和计费记录为准。

## 用 Codex 提供下一步动作

本地 [CodexModel](../ant_swarm/codex_model.py) 适用于 `run_colony` 的工具决策接口。需要已登录的 Codex CLI。Windows 上适配器优先定位原生 `codex.exe`，可用 `executable` 传入绝对路径。本次用 0.177.4 实测。先使用 `codex login status` 确认当前身份。执行以下示例会消耗 Codex 用量，示例执行器仅修改内存中的对象。

```python
from ant_swarm import run_colony
from ant_swarm.codex_model import CodexModel
from examples.colony_demo import LeaderboardEnvironment

env = LeaderboardEnvironment()
report = run_colony(
    "Run migrate first. Then use repair_api, repair_docs and repair_leaderboard "
    "to switch all consumers from score to points. Use only these four terminal commands.",
    CodexModel("gpt-6.1-sol"), env.execute, env.check, "runs/sol-demo",
    workers=3, max_calls=12, quantum=1, coordination="adaptive",
)
print(report["status"], report["calls_by_worker"])
```

适配器通过 [Codex 非交互模式](https://developers.openai.com/codex/noninteractive/) 的临时只读会话传入工具定义、当前 worker 的历史和共享视图。每次要求一份结构化决策，CLI 禁用 shell、网络搜索和多 agent 功能。模型输出的动作交给 Ant Swarm 的执行器处理。适配器不读取 DeepSeek 密钥，子进程排除以 `API_KEY` 或 `AUTH_TOKEN` 结尾的环境变量。任务和工具输出会发给所选模型，使用前请去除敏感内容。

一次 CLI 调用计入一次共享决策预算。上下文开销、推理强度及模型额度遵循实际入口。CLI 报错或超时会使任务以 `model_error` 结束，保留已用预算，不自动换模型。

## 日志与结果状态

```bash
python -m ant_swarm logs runs/colony-demo
python -m ant_swarm logs runs/colony-demo --event claimed
python -m ant_swarm logs runs/colony-demo --event evidence
python -m ant_swarm logs runs/colony-demo --event handoff
python -m ant_swarm logs runs/colony-demo --event routing
python -m ant_swarm logs runs/colony-demo --event run_finished
```

| 文件 | 内容 |
| --- | --- |
| `events.jsonl` | 按顺序记录领取、回复、证据、交接、交付请求 |
| `colony.sqlite3` | state、evidence、signals、claims 四张表 |
| `colony-summary.json` | 总调用、各 worker 调用、交接次数、最终检查、时间 |

`candidate_delivered` 表示当前没有公开失败并完成候选交付。`environment_closed` 表示可信检查报告了不可逆终局，可包含失败、成功或尚待判定的结果。`call_budget_exhausted` 和 `wall_time_exhausted` 表示相应上限到达。`model_error` 表示提供方请求失败。最终业务正确性由单独验收确定。

数据库证据的 revision 表示环境操作顺序。同题日志使用写入顺序，并未对每个事件附加 UTC 字段；JSON 原型的 `world.sqlite3` 事件另有 UTC 时间戳。

## 并发处理依赖明确的 JSON 产物

这个入口使用 `Task(artifacts, editable, check, migration)` 与 `run()`，每次模型调用只需要返回目标 JSON 的替换对象。初始示例见 [`leaderboard.py`](../ant_swarm/leaderboard.py)，版本检查见 [`world.py`](../ant_swarm/world.py)。

```bash
python -m examples.field_dependencies --out runs/field-dependencies
python -m ant_swarm logs runs/field-dependencies/watch --event ready
python -m ant_swarm logs runs/field-dependencies/watch --event claimed
```

[示例](../examples/field_dependencies.py)用同一个离线程序分别运行两次。两次都只向处理榜单的 worker 提供榜单本身和 API 的内容。第二次额外跟踪 schema 版本。两组都用 3 轮完成，调用从 6 次减到 4 次，重复写入从 2 次减到 0 次。自己的检查函数可以在发现问题时返回这样的信号。

```python
from ant_swarm import Signal

signal = Signal(
    "leaderboard",
    "Copy the field from the API.",
    reads=("api",),
    watches=("schema",),
)
```

创建任务时，目标、读取项和观察项都应是已存在的产物。模型需要读取某个产物的内容时，将它放入 `reads`。只需要等待该产物稳定，并在写入时检查其版本时，将它放入 `watches`。已知存在更远的上游时，检查函数可把相关上游编号一起列入观察项。

```python
from ant_swarm import run
from examples.field_dependencies import CopyField, field_task

report = run(field_task(watch=True), CopyField(), "runs/my-fields",
             strategy="ready", workers=3, max_calls=36)
print(report["calls"], report["stale"], report["rewrites"], report["input_bytes"])
```

默认 `signals` 开放所有当前缺陷。`fixed` 固定各 worker 可领取的范围。`ready` 先等待上游修复。`demand` 使用相同的等待条件，有多个目标竞争有限空位时优先选择下游等待者较多的目标。四者都检查读取和观察版本。CLI 的 `compare` 继续只运行原有两组，可单独运行 `python -m ant_swarm run --strategy ready` 或 `--strategy demand`。

使用 `demand` 时，`python -m ant_swarm logs 运行目录 --event demand` 会显示每次出现竞争时的选择依据。`waiting` 是每个可领取目标的下游计数，`selected` 是最终入选的目标。没有发生竞争时，不产生这类事件。实际领取顺序和轮次以 `claimed` 为准。

`summary.json` 中，`stale` 是因版本过期而被拒绝的提交次数，`rewrites` 是对曾成功写入的目标再次成功写入的次数，正常的分步改进也计入其中。`input_bytes` 累加发送给模型的系统提示和请求正文 UTF-8 字节数，排除网络封装，不能当作计费 token。

## 可执行检查交接

单文件 Python 任务可以在 `run_colony(..., max_calls=34)` 交付后，把同一版题面和源码传给 `run_feedback`。检查会话只提交测试脚本。执行器先运行原有公开检查，再执行该脚本，两次都返回非零退出码才调用修复会话。修复者能看到题面、源码、测试以及第一次运行的退出码和输出。框架会对改动再检查一次。

以下最小示例从一个已有初稿开始。需要登录 Codex CLI、安装 Docker，并预先准备本地镜像 `python:3.11-slim`。从仓库根目录运行，因为示例复用了评测目录的执行器。会产生一到两次真实模型调用。

```python
from functools import partial
from ant_swarm.codex_model import CodexModel
from ant_swarm.feedback import run_feedback
from benchmarks.run_signal_feedback import execute

check = partial(execute, image="python:3.11-slim",
                checks=["python -m py_compile solution.py && python -m doctest solution.py"])
result = run_feedback(
    "Implement total(xs) as the sum of all integers in xs, including negatives.",
    "def total(xs): return sum(abs(x) for x in xs)\n",
    CodexModel(), check, remaining=2,
)
print(result["status"], result["calls"], result["source"])
print(result["review"]["observations"])
```

接入时将 `remaining` 设为整题上限减去初稿实际请求数，把已注册的公开检查也加到 `checks`。预算不足两次会返回 `budget`，此时没有 `review`。检查没有连续失败返回 `no_trigger`，修复者保留初稿返回 `kept`，新代码复查失败返回 `rejected`，只有 `adopted` 会替换返回值里的源码。函数不写工作区，调用方决定如何保存 `result["source"]`，并可在本地记录 `review` 和 `repair`。这些记录含任务代码和工具输出，请勿公开。

自定义 `execute(source, probe)` 应在干净、断网、限时且无凭据的隔离环境里处理不可信代码，返回 `{"exit": 整数, "output": 截断的输出}`。容器启动失败等基础设施错误应抛出异常。生成的测试本身也会出错，交付仍需独立验收。

## 两份证据与版本记录

实验接口 `run_trust` 适用于已有 Python 初稿、完整公开规格和隔离执行器的场景。沿用上面的 `check` 和 `CodexModel`。规格中应包括函数签名、输入约定和可核对的行为。执行器每次都要检查代码并运行传入的脚本。入口会保留四次调用预算，少于四次时直接返回初稿。

```python
from ant_swarm.trust import Policy, run_trust

result = run_trust(
    "def task_func(xs): Return the sum of all integers, including negatives. Return 0 for an empty list.",
    "def task_func(xs): return sum(abs(x) for x in xs)\n",
    CodexModel(), check, remaining=4,
    policy=Policy(trust=True, cross=True, trail=True),
    skip_clear=True,
)
print(result["calls"], result["status"], result["strength"], result["source"])
```

首轮修订后，检查者 A 对常规和边界行为各写一份脚本，B 只根据规格和原文片段独立生成对应脚本。默认比较两个版本上的结果。第三个逻辑 worker 负责首轮和最终修订。各次调用应由无状态模型接口处理，框架显式提供需要的上下文。执行顺序为串行。单体对照 `solo=True` 始终能读取自身先前产物。

- `trust` 检查引文来源及错误位置。引文可定位只代表文字存在，不能保证断言的语义。
- `cross` 要求两个脚本具有不同的 Python 语法树，并在相同检查项上都失败。这会漏掉只有一个脚本覆盖的错误。
- `trail` 对每个检查项计算 `0.5 × 原强度 + 当前有效失败`，从 0 开始。两个不同版本连续出现失败才达到 1.5。关闭时允许一次失败发布信号。状态仅限本题本次修订，跨题不继承。
- `skip_clear=True` 时无信号直接交付首轮结果，省去末次模型请求。严格的筛选会漏报，建议在有独立验收时使用。固定预算对照保留默认的 `False`。

`signals` 记录发布给最终修复者的脚本和执行结果，`strength` 是最终版本上各项强度，`usage` 按调用列出用量。返回的 `status` 描述末次处理，例如 `kept` 表示保留首轮修订，`rejected` 表示末次候选引入新的有效失败。详见[消融实验](evaluation/trust/README.md)。
