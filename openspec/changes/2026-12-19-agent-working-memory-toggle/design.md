## 设计

1. 表单字段 `working_memory: boolean`。`formFromAgent` 在 `budgets.behavior.working_memory === false` 时为 `false`，其余（缺省或 `true`）为 `true`；`formForNewAgent` 读取个人 Native 默认值 `settings.behavior.working_memory !== false`。
2. `draftFromForm` 只在关闭时写入 `behavior.working_memory = false`，开启时删除该键。这样默认行为不固化进智能体版本，与 `memory.enabled` 的单向覆盖一致；已有显式 `true` 的版本在下次保存时收敛为缺省。
3. 该设置属于智能体自有行为（`NativePolicy`），不在 `RUNTIME_BUDGET_KEYS` 中，因此不随后空间运行配置的“跟随空间运行配置”开关隐藏；空间运行配置也不新增该字段。
4. `validate_runtime_overrides` 要求 `working_memory` 必须是布尔值，其他行为字段的既有校验保持不变，以免影响历史版本。
5. 文案放入共享 `runtimeSettingsMessages.ts`，中文与英文各一份，其他语言回退英文。

## 风险

- 该拒绝只影响新建或再次保存的智能体；已发布版本继续按自身快照执行。
- 关闭后模型失去每轮任务摘要、检查点和提醒，长任务可能更容易偏离目标；界面说明需明确这一点。
