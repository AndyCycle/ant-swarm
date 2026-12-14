# 按等待数量决定谁先工作

2026-12-14 的补充验证中，20 个新增仓库入口构成了 160 对场景。在逐题最终产物、调用数和输入正文字节数都相同的情况下，按当前下游等待数量选择工作，使总轮数从 **1,314 降到 1,236，减少 5.9%**。这是确定性构建实验，轮数用来衡量同步等待，不能直接换算为模型耗时。

## 规则

两组都等待上游修复，向 worker 发送直接输入，对间接上游只跟踪版本。每一轮重新检查当前未解决的信号。只有当可领取目标多于空闲位置时，两组才会做出不同的选择。

- `strategy="ready"` 按产物名称依次选取。
- `strategy="demand"` 统计每个可领取目标被多少个当前失败信号读取或观察。按计数从高到低选取，平局按名称。

同一个下游对同一上游只贡献一次计数。一个目标修复后，对应计数会随着信号消失。调度器从共享状态计算优先级，worker 无须互发进度报告，也无须向其他 worker 请求资源。多个目标可以同时等待同一批输入，所以计数表示依赖关系，不能预测一次写入会立即解决几项缺陷。

## 新增入口的结果

[实验条件](demand-plan.md)在新增样本派工前提交。使用[固定版本](https://github.com/AndyCycle/ant-swarm/tree/744a93b5d583854b3789dc56ba72d9ec43b6c6f0)、3 个 worker 和 36 次共享调用上限。新增图均以不同的源文件为入口，底层有 16 个模块和首次实验重叠。首次构建与局部更新各占一半。

| 场景 | 按名称的轮数 | 按等待数量的轮数 | 减少 | 不变 | 增加 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 首次构建 80 对 | 768 | 702 | 56 | 24 | 0 |
| 局部更新 80 对 | 546 | 534 | 10 | 70 | 0 |
| 合计 160 对 | 1,314 | 1,236 | 66 | 94 | 0 |

两组各通过 160/160，分别发起 2,010 次本地调用，各发送 2,130,085 字节正文。74 个场景出现多个目标竞争空位，共记录 179 次选择。54 个场景省 1 轮，12 个场景省 2 轮。按入口合计，14 个入口需要更少轮次，6 个不变。首次构建有 56 个场景出现竞争，局部更新只有 18 个。

例如 `6-benchmarks.run_new_domains_dec05-22-cold` 的一次选择中，四个候选 `m01`、`m03`、`m06`、`m15` 的下游计数依次为 11、10、11、12。按名称选择会留下 `m15`，按计数选择会留下 `m03`。该场景共出现三次竞争，最终两组均调用 22 次，总轮数从 13 降到 11。可以运行这一个场景，再查看每次竞争的计数与入选目标。

```bash
python -m benchmarks.dependency_signals --additional --case 6-benchmarks.run_new_domains_dec05-22-cold --strategies watch demand --out runs/priority-one
python -m ant_swarm logs runs/priority-one/6-benchmarks.run_new_domains_dec05-22-cold/demand --event demand
```

## 一种会变慢的情况

额外构造 13 个目标。一条链有 5 个必须顺序完成的阶段。另有 3 个互相独立的输入，5 个末端产物都同时依赖这 3 个输入。首轮只有 3 个空位。

按名称选取时，链的首项与两个独立输入同时启动。按计数选取时，链的首项只有 4 个下游，另外三个输入各有 5 个下游，链的首项要等到第二轮才启动。两组都调用 13 次，按名称用 5 轮，按计数用 6 轮。这是专门构造的反例，单列在[回归测试](../../../tests/test_demand.py)中，没有加入新增样本的 160 对统计。

有明显长链或各任务耗时悬殊时，单看下游数量有局限。`demand` 保留为可选规则。模型将如何处理这些输入仍需真实模型实验验证。

## 原 240 个场景的复跑

两种顺序在原 240 个场景中均通过 240 个，分别调用 3,523 次，输入各为 2,841,693 字节。按计数优先时有 27 个场景减少轮数，213 个不变，合计从 1,915 轮降至 1,877 轮。原先按名称排序的 240 条对照与[上一个实验](README.md)逐项一致。这些数据参与过规则选择，不能当作额外的独立验证。

两批实验共核查 800 次运行的最终数据库、版本和调用记录，逐条复核了 643 次出现竞争时的等待数量与入选目标。

## 复现

在仓库根目录运行。以下命令只用 Python 3.11 以上的标准库，不会调用外部模型。

```bash
python -m benchmarks.dependency_signals --additional --strategies watch demand --out runs/priority/additional
python -m benchmarks.dependency_signals --strategies watch demand --out runs/priority/original
python -m benchmarks.audit_demand --root runs/priority --out runs/priority-audit
```

仅从公开的[逐场景 CSV](demand.csv)重算[汇总](demand-summary.json)，或单独执行回归测试，可使用以下命令。

```bash
python -m benchmarks.audit_demand --metrics docs/evaluation/dependencies/demand.csv --out runs/priority-stats
python -m unittest discover -s tests -p test_demand.py -v
```

[审计摘要](demand-audit.json)记录最终对象核验和竞争次数。[五组依赖实验](README.md)说明为什么要把调度需要知道的版本关系与 worker 需要阅读的内容分开。
