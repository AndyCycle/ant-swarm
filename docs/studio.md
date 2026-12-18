# Ant Swarm Studio

在仓库目录执行 `python -m ant_swarm.studio`，或安装后运行 `ant-studio`。需要 Python 3.11 或更高版本。使用 `--no-browser` 关闭自动打开浏览器，`--port 8766` 改端口，`--out runs/my-studio` 单独保存运行记录。服务只接受来自 127.0.0.1 的本地访问，使用完毕可在启动终端按 Ctrl+C 结束。

## 从演示到自己的任务

1. 首次启动会在内存中运行一次排行榜字段迁移。三个模拟成员按检查结果逐项把 API、文档、排行榜的字段改为 points。点击中心的共享环境可以查看证据。
2. 在「模型接入」选择供应商。输入 API 基址和密钥后保存连接，或事先在启动服务的环境里设置下表变量。密钥不会回显。再次点开供应商可指定模型测试连接，每次测试请求一次模型。预设、已安装和已配置都只描述本机状态。
3. 在工作台点击某个成员，选择供应商，输入实际可用的模型 ID 或部署接入点 ID。可以应用到所有成员，或分别设置。保存编队后，在标题旁的下拉菜单中切换。移除成员即可做单体对照。浏览器只保存成员选择和调度参数，切换编队不会自动重建服务端连接。
4. 点击「当前任务 → 编辑」，切换自定义文本任务。示例目标为“给新用户撰写发布说明，说明如何登录和导出数据”，交付物分行填写“发布说明”“验收清单”。每一项由成员通过 `put N` 加换行写入，`read N` 读取。每次最多写入 16,000 个字符。工作台不运行 shell，不直接修改磁盘上的项目。自定义任务需全部成员使用真实模型。
5. 选择调度策略、共享预算和紧凑模式，点击「运行任务」。停止请求在当前模型调用返回后生效。通过「交付物」复制结果，通过「用量」查看分成员调用及 token，通过「运行记录」回看或导出日志。自定义任务的公开检查只验证每项非空，内容质量需另外验收。

## 供应商与模型

HTTP 接口使用 Chat Completions 兼容格式。下表链接指向相应供应商的接口说明。工作台提供的 ID 只是示例，实际可用模型由账户与地区决定。基址填到版本路径，框架会追加 `/chat/completions`。同一供应商在同一进程内共用一个连接，成员可使用不同 ID。

| 选择 | 凭据或运行条件 |
| --- | --- |
| [Ollama](https://docs.ollama.com/api/openai-compatibility) | 先在本机启动模型，默认 11434 端口 |
| LM Studio / vLLM | 本机默认 1234 端口，可改回环基址，可选 `LOCAL_API_KEY` |
| Codex CLI | 需要安装并登录，工作台沿用现有 CLI 决策驱动 |
| [OpenAI](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | `OPENAI_API_KEY` |
| [Claude](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk) | `ANTHROPIC_API_KEY`，使用兼容接口 |
| [Gemini](https://ai.google.dev/gemini-api/docs/openai) | `GEMINI_API_KEY` |
| [DeepSeek](https://api-docs.deepseek.com/) | `DEEPSEEK_API_KEY` |
| [豆包 Seed · 火山方舟](https://api.volcengine.com/api-explorer/?action=ChatCompletions&serviceCode=ark&version=2024-01-01) | `ARK_API_KEY`，填写开通的模型或接入点 |
| [MiniMax 国内](https://platform.minimaxi.com/docs/api-reference/text-openai-api) | `MINIMAX_API_KEY` |
| [腾讯混元 HY](https://cloud.tencent.com/document/product/1729/111007) | `HUNYUAN_API_KEY` |
| [Together AI](https://docs.together.ai/docs/openai-api-compatibility) | `TOGETHER_API_KEY` |
| [Groq](https://console.groq.com/docs/overview-refresh) | `GROQ_API_KEY` |
| [Hugging Face 推理服务](https://huggingface.co/docs/inference-providers/index) | `HF_TOKEN` |
| 自定义兼容服务 | `ANT_CUSTOM_BASE_URL` 和 `ANT_CUSTOM_API_KEY`，或在页面设置 |

可以用 `ANT_<供应商编号大写>_BASE_URL` 覆盖默认基址，例如 `ANT_SEED_BASE_URL`。支持的编号见 [providers.py](../ant_swarm/providers.py)。密钥用环境变量传入或在页面的密钥框内输入，避免写入基址、任务或模型名。非本机接口使用 HTTPS。页面提交的密钥保存在服务进程内，重启或清除后恢复环境配置。仅在可信本机使用，勿将服务暴露到公网。

混编时，每个供应商会接收任务、其成员的历史以及共享证据。将敏感任务限定在允许接收这些内容的端点。运行目录中的数据库、事件和导出 JSON 包含用户内容与模型输出，分享前请审阅，勿提交到公开仓库。

## 编程接口

```python
from ant_swarm import run_colony
from ant_swarm.providers import client

workers = {
    1: client("ollama", "qwen3:8b"),
    2: client("deepseek", "deepseek-flash"),
    3: client("codex", "gpt-6.1-sol"),
}
result = run_colony(instruction, workers, execute, check, "runs/mixed",
                    workers=len(workers), max_calls=36, quantum=2,
                    coordination="adaptive", pack_evidence=True, evidence_format="records")
```

`instruction`、`execute`、`check` 由业务方提供，见[使用说明](usage.md)。传入单个模型仍会让所有 worker 共用该驱动。传入映射时键必须为从 1 开始的连续编号。每个成员独立保留历史，按工作段串行领取信号，所有成员共享环境和调用预算。HTTP 驱动要求模型返回一个含工具名及参数的 JSON 决策，无法解析时记录 `invalid_decision` 并结束，不把原始响应作为错误文本写入日志。

## 如何评价通信开销

活动日志来自实际事件。拓扑连线表示可用的交接路径，发光节点表示当前领取者。证据传递大小按每次领取新增的 UTF-8 视图计算，未计工具定义、完整历史重传和 HTTP 封装。紧凑模式使用结构化记录、复用引用并优先保留近期完整证据。模型用量来自独立的响应计数。缺失的用量显示为横线。

| 排行榜离线示例，三成员，每段一次调用 | 标准视图 | 紧凑视图 | 公开检查 |
| --- | ---: | ---: | ---: |
| 信号轮换 | 1,885 B | 1,549 B | 均为 3/3 |
| 自适应续领 | 1,793 B | 1,442 B | 均为 3/3 |

这是可重复的环境通信测试。它衡量固定样例的交接负载，尚不能判断跨厂商混编的任务通过率或费用。真实运行验证覆盖 Codex CLI 与离线模拟混编，以及两个 Codex 成员的文本任务。OpenAI、Claude 和 Gemini 的路由与密钥隔离用本机 HTTP 测试服务验证，其他预设检查了连接构造。未调用各家付费 API。
