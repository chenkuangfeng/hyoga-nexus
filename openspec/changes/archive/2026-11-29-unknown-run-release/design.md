# 设计

复核 WeKnora internal/agent/engine.go 的完成事件收尾和 suspend.go 的等待状态保留，以及 GenericAgent agent_loop.py 的退出结果：执行退出必须显式记录结果，等待与终态须区分。本项目保留 unknown 阻塞与显式解除，不迁移参考项目的进程内状态。

复用 completion._finish 将未结束 Run 置为 interrupted / worker_lease_expired，保留事件、审计、快照和未完成调用分类。仅在显式解除时收尾，避免启动恢复提前分类调用影响安全自动解除判断。两个账本解除入口共享收尾函数；关闭旧 Outbox，防止重放。启动修复仅匹配 terminal 账本关联的非终态 Run，兼容此前遗留数据。所有写入与账本变更同事务。
