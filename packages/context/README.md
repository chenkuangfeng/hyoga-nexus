# Nexus 共享上下文

`nexus_context` 为多个执行器提供上下文装配、预算和摘要能力。唯一的本地依赖为 `nexus_core`。平台管理会话、来源授权和存储，Worker 为每次运行创建独立的提供者注册表。

运行 `uv sync --locked --extra dev` 安装工作区。消费已有快照时可使用以下接口。

```python
from nexus_context import extend_snapshot
from nexus_core.runtime import RunRequest

snapshot = extend_snapshot(base_snapshot, authorized_blocks)
request = RunRequest(run_id, snapshot.messages, budget, snapshot=snapshot)
```

在根目录运行 `uv run --locked pytest tests/test_context_assembly.py tests/test_compaction_recovery.py`。离线对照样例见[上下文评估](../../evals/context-performance/README.md)。

- [功能需求](docs/requirements.md)
- [设计与边界](docs/design.md)
