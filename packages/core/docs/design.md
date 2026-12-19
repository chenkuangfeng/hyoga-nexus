# 共享契约设计

`runtime/__init__.py` 与 `native/__init__.py` 仅导出；模块间只依赖本包类型及 Python 标准库。同一类型仅定义一次，因此旧入口与细分模块的类型身份相同。

| 模块 | 类型/职责 |
| --- | --- |
| `runtime/models.py` | ModelMessage/Request/Chunk、ChatModelPort；工具定义引用 tools 模块 |
| `runtime/tools.py` | 工具定义、调用、结果和执行端口；取消依赖 cancellation 模块 |
| `runtime/budgets.py` | 执行预算、可持久化进度 |
| `runtime/events.py` | 生命周期事件和异步 hook 端口 |
| `runtime/store.py` | 消息/事件/进度持久化端口，具体事务留在平台 |
| `runtime/errors.py`、`cancellation.py` | 稳定 RuntimeFault 与取消能力 |
| `runtime/memory.py`、`sandbox.py` | 记忆草稿与隔离执行能力契约，接口不表示已有真实后端 |
| `runtime/outcomes.py` | 执行结束结果 |
| `native/policy.py` | 内置工具集合与 NativePolicy 配置验证 |
| `native/public_tools.py` | Native 公开工具基础层级、运行时动作映射（`ACTIONS`）与编辑器聚合目录（`CATALOG_ACTIONS`） |
| `native/tool_guidance.py` | 根据已授权的动作生成 Native 与 MCP 共用的英文用途和参数说明，不改变校验约束 |
| `native/hooks.py` | HookContext/HookTransform，共享消息与变换数据 |
| `egress.py` | 受保护的出站下载：只允许公网地址、逐跳校验重定向、连接已校验的字面地址、字节与时间上限；`web_fetch` 与技能远程安装共用 |

这次拆分保留原 DTO/Protocol 字段与方法，不增加供应商私有状态、ORM 或第二个执行循环。真正的协议请求构建、历史重放和上下文压缩由 runtimes 实现。

## 上下文内容契约

`runtime/context.py` 提供 `ContextDependency`、`ContextBlock`、`ContextBuildInput`、`AssemblyManifest`、`RunContextSnapshot` 与 `ContextProvider`。依赖标识引用来源与版本，不代表授权；块明确角色、位置、生命周期与信任级别，正文摘要由实际文本计算。`ModelMessage.context_source` 是宿主赋予的贡献名，供可信 hook 的持久化来源记录使用，不成为供应商指令。

`runtime/context_assembly.py` 的 `RequestContextAssembler` 是无 I/O 的确定性装配器，由平台准备与 Native 共用；放在 core 是为了避免 platform 导入 runtimes。它只使用本包 DTO 和标准库，拒绝重复贡献名，不在未完成的工具交换后插入尾部资料。v1 复现现有消息布局；v2 资料尾置已有纯装配支持，但未通过真实模型评测前不作为默认布局。工具 schema 仍是请求的独立字段。

ModelRequest.parallel_tool_calls 为默认 True 的附加布尔字段，由执行器传入既有并行策略，再由供应商适配器翻译；无工具请求不发送相关 wire 参数。单次响应包含多个调用与工具实际并发是不同层次，工具网关与调度约束保持独立。

`runtime/failures.py` 定义失败原因白名单、诊断过滤和服务端可读说明，`RuntimeFault.details` 与 `RuntimeOutcome.error_details` 携带 `reason`、`used`、`limit`。仅 Codex 通道关闭和进程退出可附加白名单 `phase`、`diagnostic` 和有界整数 `exit_code`，不改变异常字符串和既有错误码。模型重试包装须保留受控诊断。`ExecutionBudget.max_seconds` 缺省为 600，契约单位继续是秒。

摘要能力契约 `runtime/compaction.py::SummaryModelLimits` 只携带授权应用解析的模型窗口、输出容量和身份键，未知容量为 0，不包含 ORM 或凭据。`ModelChunk.input_tokens_total` 为可选的、已包含缓存的实际输入计数，供路由之后统一判断压缩效果；旧生产者不填时保持兼容。Native 的空间预算及调用超时在Run提交时冻结，不授予模型或工具权限。

## 工具输出来源契约

`ModelMessage` 与 `ToolResult` 追加可选 tool_output_id 和 output_complete，前者为宿主创建的外置公开输出引用，后者标记公开输出是否完整保存。字段属于来源元数据，不赋予读取权限，不作为供应商协议消息的额外指令；旧构造和快照缺失时使用默认值。平台将其保存在 messages.runtime_metadata，恢复与审批路径均保留，原文读取仍由平台实时授权。

ModelRequest.use_provider_output_default 默认False，普通调用保持显式生成上限。摘要设置True时，适配器省略可选wire生成上限；max_output_tokens整数仅为必须指定上限的协议提供兼容回退，不代表已发送参数。默认模式本地缓冲容量独立于该回退值，正文接受预算由Runtime校验。该字段不参与消息持久化或权限授予。

NativePolicy只序列化当前可编辑功能字段；恢复次数、退避与工具循环阈值为ClassVar内部常量。ExecutionBudget的累计错误/模型请求护栏不接受用户构造参数。core.native.tool_context按唯一模型窗口派生工具内联、整批、预览与分页边界；与工具授权及来源元数据独立。

`RunRequest.snapshot` 为可选的单次运行快照，提供时其消息序列必须与请求一致。未传快照的兼容调用不产生额外授权。装配清单的读取水位只描述规划输入，外部线程的接收确认由平台单独管理。

## 专题导航
- [运行时契约](design/runtime.md)
