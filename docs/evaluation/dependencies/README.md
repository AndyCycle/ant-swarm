# 并行协作时，哪些信息需要送给 worker

2026-12-14 的离线实验中，**调度器知道完整的上游关系，worker 只读取直接输入**，可以得到和发送全部上游内容一样的 240 份结果。两组的领取顺序、各次版本快照和最终产物逐一相同，发送给 worker 的输入正文减少 **46.3%**。

这是对并发调度和信息传递的受控实验。采用真实的 `Task`、线程池、公开检查和 SQLite 版本校验，worker 是只根据收到的输入计算构建摘要的本地程序。没有模型请求或 API 费用。通过率衡量在预算内修复整张依赖图的能力，不能外推成 LLM 编程通过率。

如果可领取的目标多于空闲 worker，可继续查看[按下游等待数量决定领取顺序的实验](demand.md)。

## 五组对照

每个场景使用 3 个 worker，共享 36 次调用。180 个场景由五类依赖图构成，另 60 个取自这份仓库五个入口的导入结构。各组均包含 120 次首次构建和 120 次局部更新。验收程序从源摘要按依赖顺序独立重算整张图，核对每个最终产物。

| 策略 | 首次构建 | 局部更新 | 全部通过 | 调用总数 | 总轮数 | 输入正文字节 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 固定分派 fixed | 58/120 | 83/120 | 141/240 | 5,739 | 2,351 | 5,493,443 |
| 开放领取 signals | 57/120 | 87/120 | 144/240 | 5,716 | 2,057 | 5,451,878 |
| 等待直接输入 ready | 120/120 | 106/120 | 226/240 | 3,874 | 1,853 | 3,122,753 |
| 等待全部上游并发送内容 all_inputs | 120/120 | 120/120 | 240/240 | 3,523 | 1,915 | 5,287,317 |
| 等待全部上游，间接输入只跟踪版本 watch | 120/120 | 120/120 | 240/240 | 3,523 | 1,915 | 2,841,693 |

![五组实测和链式任务的逐轮写入图](outcome.png)

**等待时机。** 与开放领取相比，等待直接输入使 82 个失败场景转为通过，没有反向变化。它避免了全部同轮直接依赖冲突，但局部更新仍有 370 次重复写入。补充间接上游关系后，剩余 14 个失败场景全部完成。36 个独立任务场景里，开放领取、等待直接输入和观察全部上游都只用 414 次调用、144 轮。

**信息量。** `all_inputs` 和 `watch` 都用 `strategy="ready"`。两组知道相同的上下游关系，唯一差异在于是否把间接上游的内容也放进 worker 快照。只传直接输入后，192 个场景的正文变短，48 个不变。在仓库导入图的 60 个场景中，传输量从 859,586 字节降至 638,054 字节。统计口径为系统提示和任务正文的 UTF-8 字节，不含本地依赖图、版本检查、API 封装或输出。

**完成同样工作所需的资源。** 只看五组共同成功的 139 个场景，开放领取用 2,106 次调用、831 轮，观察全部上游用 1,332 次调用、689 轮，分别减少 36.8% 和 17.1%。在全部 240 个场景中，观察全部上游比开放领取少用 2,193 次调用，但有 27 个场景需要更多轮次。同步轮数不能直接换算成实际延迟。

**两种返工。** `stale` 表示读取或观察的版本在写入前发生变化，这次提交被拒绝。`rewrites` 表示某个产物在同一次运行中已经成功写入，之后又被成功改写。开放领取组这两项分别为 430 和 2,125。开放式创作任务的重复写入可以是有意改进，本实验的每个构建结果则由输入唯一决定。

[审计记录](audit.json)覆盖 1,200 次运行、22,375 次本地 worker 调用。每次领取的版本、写回是否过期、最终数据库内容及各项累计指标均从运行记录重新核对。

## 为什么观察版本能减少返工

假设一个产物依次经过 schema、API、榜单三个阶段。schema 刚收到更新，API 暂时与旧 schema 一致，榜单又存在一个需要立即修复的字段错误。只检查相邻两层时，榜单先复制旧 API 就能通过当时的公开检查。随后 schema 和 API 陆续变化，这份提交又要重做。

```python
Signal("leaderboard", "Copy the field from the API.",
       reads=("api",), watches=("schema",))
```

在 `strategy="ready"` 下，程序用 `reads` 和 `watches` 的并集决定是否等待，并在写回时校验它们的版本。worker 只收到目标和 `reads` 对应的正文。只需要一个变化信号的上游，不必把内容发送给模型。

这个机制在本实验里有一个可验证的下界。每个与正确结果不同的初始产物至少需要写一次，因为每次只能改一个目标。如果输入固定、依赖无环、全部祖先已知、局部检查精确、worker 一次就能按直接输入算对，那么某个目标获准领取时，它的全部祖先已通过当前检查。从源头沿依赖顺序推导，这些祖先都已经是最终值。该次写入也就是最终值，同轮的其他目标无法让它过期。只要预算足够，每个需要变化的产物只写一次即可。

全量输入组和只观察版本组知道相同的依赖关系，局部计算又只使用直接输入，因此预期它们的调度顺序和结果相同。若实际任务的模型必须阅读上游内容才能理解业务约束，这个前提就不成立。

## 一条链的实际写入顺序

`0-chain-18-partial` 的第 1、4、7、8、14 个节点发生了源变动。开放领取和只等待直接输入两组都执行了 36 次写入，其中各有 18 次后来被覆盖，最终分别有 12 和 13 个节点正确，两组均未通过。它们都没有发生旧版本提交。版本检查能阻止已过期的写入，无法预知未来还会被更新的上游。

两组知道全部上游关系的策略均在 18 次调用内完成，按顺序用了 18 轮。把所有祖先的内容传给 worker 用了 37,323 字节，只发送直接输入用了 12,515 字节。链式更新需要逐层推进，虽然调用数下降，轮数却高于未通过的直接依赖组的 16 轮。

## 如何自己核对

从仓库根目录使用 Python 3.11 以上版本。运行下列命令无需 API、网络或容器，输出目录应当是新目录。

```bash
python -m examples.field_dependencies --out runs/field-dependencies
python -m ant_swarm logs runs/field-dependencies/watch --event ready
python -m benchmarks.dependency_signals --case 0-chain-18-partial --out runs/one-chain
python -m ant_swarm logs runs/one-chain/0-chain-18-partial/watch --event claimed
```

只复算已发布的 [1,200 行逐场景指标](cases.csv) 或从头运行全部场景，可分别使用以下命令。从头运行会为每次尝试创建独立 SQLite 数据库，需要数分钟至数十分钟。

```bash
python -m benchmarks.dependency_signals --metrics docs/evaluation/dependencies/cases.csv --out runs/recomputed
python -m benchmarks.dependency_signals --out runs/dependency-full
```

[完整汇总](summary.json)按图类型、来源、更新方式和规模分组。[逐轮记录](chain.csv)可用于重绘本文图表，重绘需要 Matplotlib 和中文字体。

```bash
python scripts/plot_dependencies.py docs/evaluation/dependencies --out runs/dependencies.png
```

初始三组使用 [15bc0c8](https://github.com/AndyCycle/ant-swarm/tree/15bc0c845cfbfbc8c8c2a2bdfb2cc7b9a2991db5)，补充两组使用 [87c10f0](https://github.com/AndyCycle/ant-swarm/tree/87c10f05caa8ab997f2dfbc9be8aae7fd52017ae)。[初始方案](plan.md)及[追加对照的原因](watch-amendment.md)分别在对应组开始前提交。要复现分批审计，按以下命令分别运行两批并使用[审计程序](../../../benchmarks/audit_dependencies.py)读取两个目录。

```bash
python -m benchmarks.dependency_signals --strategies fixed signals ready --out runs/base
python -m benchmarks.dependency_signals --strategies all_inputs watch --out runs/extension
python -m benchmarks.audit_dependencies --base runs/base --extension runs/extension --out runs/audited
```

## 适用范围

[输入清单](imports.json)来自本仓库五个真实入口的静态导入关系，实验只沿这些关系更新摘要。它没有要求模型理解模块含义、修复源码或发现隐藏依赖。生成图也有重复拓扑和名称置换，因此场景数不能当作同等数量的独立编程题。真实模型的对照、费用与服务中断记录见[同题协作实验](../coordination/README.md)。

把这条规则用于实际项目时，应由执行器或检查函数提供有依据的依赖关系。若某个上游的内容是完成当前工作的必要输入，应放在 `reads`。若只需跟踪其变化，把它放在 `watches`。当检查本身不可靠、依赖信息缺失或存在多轮反馈时，依然需要独立验收。
