# 设计

参考 Octop `runtime_limits.py` 的显式配置覆盖/删除继承语义、GenericAgent `a9a36b4` 的 `agent_loop.py` 的模型回合循环，沿用 Nexus Native 执行器。界面参考 WeKnora `e1f9a6166` 的 `frontend/src/views/system/SystemSettings.vue` 的标题、说明、分组设置行与数字控件，采用 TDesign 和已有样式变量；本项目增加统一保存与版本冲突提示，确保默认值和硬上限原子校验。

`global_runtime_settings` 单例存储 version、defaults、hard_limits，Alembic 建表。defaults 包含 budgets 与 behavior。预算字段沿用 ExecutionBudget，排除模型派生上下文和旧字符预算；behavior 开放重试、工具循环和上下文整理相关数字字段。硬上限只约束预算，缺省空值不设置上限。Token 0 表示无限、请求数 0 表示自动：比较硬上限前先处理无限并解析自动请求数。默认值不得超过硬上限。

`GET/PUT /api/v1/platform/runtime-settings` 仅平台管理员可调用；PUT 使用 expected_version，乐观锁和审计同事务，未知字段、非有限数、错误类型、非法比例均拒绝。个人 Native 默认读取合并全局值，但新智能体不再复制运行预算；非运行偏好保留。

提交 Run 在既有事务中通过 catalog 解析全局默认、智能体显式值及硬上限，快照写入预算和全局版本；Worker 读取快照，旧快照无版本标识继续走历史路径。模型上下文窗口仍由模型和智能体的 K 配置解析。智能体编辑器新增整体“跟随全局运行配置”，显式模式保留旧值并补齐此前隐藏的时间/错误/请求次数设置；跟随模式删除受管理字段，保留工具权限、绑定、模型生成参数等配置。

主要验证：权限隔离、错误输入、乐观锁、0 语义、覆盖与硬上限、Run 冻结/恢复、旧版本兼容、编辑器映射、导航与保存反馈、迁移回环和前端检查。
