# 运行恢复

## Requirements

#### Requirement: 解除未知运行须释放真实执行位
解除 unknown 时必须将尚未结束的 Run 标记 interrupted，关闭其待投递任务，并原子释放账本。已结束 Run 不重复生成终态事件。启动时必须修复已释放账本关联的历史非终态 Run，不执行模型或工具。

#### Scenario: 解除后继续同会话
旧 Run 为 running、waiting_input 或 waiting_approval，重启后被标记 unknown；解除后旧 Run 为 interrupted，后续排队 Run 可以完成，不触发会话唯一约束。
