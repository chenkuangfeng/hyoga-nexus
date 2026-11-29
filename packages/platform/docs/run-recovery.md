# 运行恢复与会话执行位

同一会话可以排队多个 Run，但数据库部分唯一索引只允许一个 Run 处于 `running`、`waiting_input` 或 `waiting_approval`。

worker 启动时递增进程代次，将旧代次已领取的账本条目标记为 `unknown`，不会重放模型或工具。结果未知的运行继续阻塞会话，直到用户或管理员显式解除；定时任务与配置允许的安全运行沿用自动解除策略。

`runs/session_ledger.py` 的解除入口在同一事务内释放账本、将尚未结束的 Run 记为 `interrupted`（`worker_lease_expired`），并关闭待投递任务和租约。终态事件、审计、会话快照及未完成调用分类复用 `runs/completion.py`。已结束的 Run 不重复写终态事件。

worker 启动时调用 `reconcile_released_runs`，修复历史上账本已为 `terminal`、Run 却仍未结束的记录。修复保留历史，不删除数据库，也不重新执行任何工具。尚为 `unknown` 或 `started` 的账本不参与此修复，以保留安全判断与人工解除边界。

回归验证：`uv run --locked pytest tests/test_unknown_recovery.py tests/test_session_ledger.py tests/test_dispatch_ledger_integration.py tests/test_worker_concurrency.py`。
