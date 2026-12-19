# 上下文与 token 性能基线（固定会话集）

性能验收范围见[路线图第 7.1 节](../../docs/roadmap.md)。

## 内容

- `cases.py`：20 段固定会话，覆盖单次与多次工具调用、短到超长的输出、多轮对话、依赖上一轮工具结果的追问。会话集固定：修改已有用例会使历史基线失效，需要新增用例。
- `harness.py`：在独立内存数据库中，通过真实 worker 路径（`run_once`）逐段执行，记录每回合的数据库事务数、`run_events` 条数、模型请求数、送入模型的字符数和耗时。

## 运行

在仓库根目录执行：

```bash
uv run python evals/context-performance/harness.py                       # 全部 20 段
uv run python evals/context-performance/harness.py --case followup-9000  # 单段
uv run python evals/context-performance/harness.py --behavior '{"tool_output_inline_limit": 4000}'
uv run python evals/context-performance/harness.py --json out.json       # 每回合明细
```

`--behavior` 以 JSON 对象合并进 Native 行为设置，用于比较不同策略配置。`followup-no-reader-*` 关闭读取工具绑定，用于对比旧的 4000 字符截断。

## 当前状态

- 默认模型是脚本化的（`ScriptedModel`），因此输出的是**平台侧**指标：事务数、事件数、输入字符数、耗时。它**不反映回答质量**，也不能用来比较模型正确率。
- 尚未采集：`cached_tokens`、模型耗时、真实 token 用量。这些需要配置真实供应商后，通过 `run_case(case, model_factory=...)` 替换模型工厂采集。
- `baseline.md` 尚未生成。在真实模型上采集后再写入，不使用脚本化结果冒充基线。
- 质量评测（追问正确率）见同一变更的第六节，需要真实模型。

## 提示前缀结构对比

执行 `uv run python evals/context-performance/prompt_prefix_benchmark.py`，复用 `cases.py` 的 20 段固定语料，对比工作记忆在历史前与尾部时的共同消息前缀字节数。结果写入 `prompt-prefix-results.json`，解释与验证限制见 [报告](prompt-prefix-report.md)。此脚本不调用真实模型，也不报告缓存 token 或回答质量。


## 压缩交接质量评估

`uv run --locked python evals/context-performance/compaction_quality.py --json /tmp/compaction.json` 使用固定合成场景评估输入预算、首尾事实、早期约束、中英文和工具证据保留；`compaction-structural-results.json` 是本次离线结果，不是模型质量或缓存命中率。

在线入口接受 `--model-factory module:function`，工厂必须使用应用既有授权、凭据解析、网络和请求计数路径构造 ModelPort，并在每次尝试复核权限。入口对同一批合成场景实际生成摘要后追问，输出精确锚点命中、usage 和耗时；精确匹配只是可复现代理指标，语义正确性仍需人工评审。工厂不在报告中记录凭据。当前配置数据库没有模型版本，本次未执行在线摘要、回答质量及真实缓存收益验收。

### Native 上下文回退演练

在含提交 `411f4ef4` 的仓库根目录运行 `uv run --locked python evals/context-performance/rollback.py`。脚本将该版本的 Runtime 导出到临时目录。三个独立进程依次使用当前版本、迁移前版本和当前版本，在同一临时 SQLite 库内运行两个租户的脚本模型。校验规划器来源、相邻摘要的覆盖关系、原始消息数、当前问题不重复和跨租户隔离。每轮通过平台接口写入合成检查点，未接入线上模型。演练保留当前平台权限和数据库结构，不执行生产降级或切换 Git 分支。

## Native 离线对照

在仓库根目录运行 `uv run --locked python evals/context-performance/native_variants.py`。每组 20 轮，比较 10、50、100、500 个 MCP 工具的三种选择策略，在第 11 轮撤权。使用 100、1000、10000 条合成历史比较 v1 与 v2 的共同消息数，并执行四线程纯组装一致性检查。脚本不访问外部模型或业务数据库。数据库准备、SQL 与万条读取使用同目录 assembly_benchmark.py。
