# 研究用 benchmark 脚本

这个目录保留 Ant Swarm 的研究接入、环境准备和评分代码。核心库、离线示例及测试均可独立使用；完整 benchmark 还需要第三方环境、公开题库、固定镜像和原评分器。

公开结果和说明位于 [docs/evaluation](../docs/evaluation/README.md)，模型接入与日志用法位于 [docs/usage.md](../docs/usage.md)。本仓库发布了汇总、逐题指标、协议与审计摘要，原始轨迹和数据缓存位于本地被 Git 忽略的 `runs/`。

## 并发依赖实验

[`dependency_signals.py`](dependency_signals.py) 使用本地构建器、生成图和固定的仓库导入图。运行 `python -m benchmarks.dependency_signals --case 0-chain-18-partial --out runs/one-chain` 即可复现一组局部更新，省略 `--case` 运行全部场景。`freeze_imports.py` 从历史 Git 提交导出导入图。`audit_dependencies.py` 对分两批运行的 SQLite 数据库重查每次领取、写回和最终产物。见[逐场景结果](../docs/evaluation/dependencies/README.md)。

另可使用 `--additional --strategies watch demand` 在 20 个新增入口上测试下游计数优先的选择方式。`audit_demand.py` 核对实际派工和每次竞争中的计数，或直接复算公开 CSV。见[额外入口和反例](../docs/evaluation/dependencies/demand.md)。

## 环境证据与交接实验

[续跑和 GPT-6.1-Sol 对照](../docs/evaluation/coordination/resumed/README.md)可直接从公开 CSV 复算。`audit_coordination.py --available` 保留所有已评分记录，`coordination_stats.py --by-round` 只用六组齐备的题作比较。复测第一轮、第二轮和两轮共同子集有重叠。

如已准备原始环境，可将 `ANT_SWARM_EVAL_OUTPUT` 指向与 DeepSeek 分开的新目录，运行 `python -m benchmarks.run_codex_colony /path/to/holdout-1-protocol.json`。该命令会实际调用已登录的 Codex。协议文件来自原始冻结运行，包含镜像与输入哈希。先按第二轮尚缺的 14 个 adaptive 位置运行，再按冻结顺序运行余下 28 题。用 `--limit 1` 可先试第一题。以另一个新目录和 `--short-code` 运行 12 道短工作段代码题。

本次使用 [26104bb](https://github.com/AndyCycle/ant-swarm/tree/26104bb95071c95a7f99056ca8a54e99d43688d6) 的冻结控制器与执行环境，只额外载入 [Codex 适配器](../ant_swarm/codex_model.py) 和 [试验入口](run_codex_colony.py)。首轮入口来自 [89f11b8](https://github.com/AndyCycle/ant-swarm/tree/89f11b825ac73821ad69057fc4c01ec27ce30645)，短工作段组增加了 `--short-code` 参数。已有原始轨迹时可运行 `python -m benchmarks.audit_codex_colony --root 运行目录 --protocol /path/to/holdout-1-protocol.json --out 导出目录`，短工作段组另加 `--short`。

见[实验方案](../docs/evaluation/coordination/plan.md)和[六组实测与离线回放结果](../docs/evaluation/coordination/README.md)。`replay_coordination.py` 只回放已保存的动作顺序。`coordination_fixtures.py` 准备独立复测题，`run_coordination.py` 冻结配置、调度六组策略并独立评分。`coordination_models.py` 实现仅供实验使用的沟通对照。`audit_coordination.py` 校验本地记录并导出指标，`coordination_stats.py` 只需逐题 CSV 即可重算统计结果。

`verify_closed_prefix.py` 在新环境中重放截至首次终局的动作，与原评分器核对结果。`replay_packing.py` 在固定动作和历史回读请求下比较证据预览的布局。`replay_records.py` 逐条解码检查可逆性，分别统计新增的领取正文、累计输入正文及前缀变化。三者都使用本地原始轨迹，不发起模型请求。

## 2026-12-05 的代码入口

| 文件 | 作用 |
| --- | --- |
| `run_colony_eval.py` | 48 题、五组配置的调度入口 |
| `colony_suite.py` | 组合固定题集，连接原始环境与评分 |
| `colony_executor.py` | 单体检查与同题协作的共同执行实现 |
| `colony_public_checks.py` | 只根据可见输入和状态执行检查 |
| `colony_gateway.py` | 复用模型转发协议，按整题约束调用预算 |
| `summarize_colony_eval.py` | 汇总指标、配对增量与恢复题敏感性结果 |
| `validate_colony_eval.py` | 核对预算、模型参数、镜像、证据和成绩 |

这些脚本最初在 Windows 研究工作区运行，部分入口沿用该工作区的解释器与缓存路径。第三方依赖位于 `runs/bench-inputs/`，包括固定的 Loopx 源码、mini-SWE-agent 环境、SWE-bench 环境及数据。仅安装主包不会自动下载这些依赖，也不会启动完整评测。

## 复跑前需要准备

1. 参考对应 `prepare_*`、`*_suite.py` 和 `*_research` 脚本获取公开数据，遵守各上游许可证。
2. 安装固定版本的框架、Docker 镜像及评分环境，检查脚本的解释器路径。
3. 为新实验设置新的 `ANT_SWARM_EVAL_OUTPUT`，保存协议和镜像标识。
4. 在模型候选生成前验证评分器；候选执行时只暴露题目和公开反馈。
5. 使用独立评分器运行最终隐藏检查，再汇总所有成功和失败候选。

完整代码保留了原研究路径约定；跨机器的 benchmark 一键安装器尚未提供。建议先运行主项目中的两个离线示例，检查核心协作接口，再接入自己的任务环境。
