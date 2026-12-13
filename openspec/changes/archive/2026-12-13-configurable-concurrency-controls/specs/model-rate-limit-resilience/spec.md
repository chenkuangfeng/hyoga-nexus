## ADDED Requirements

### Requirement: 部署级模型并发默认值

模型路由 SHALL 支持 `[model].max_concurrency` 作为进程级冷却注册表的默认静态并发上限；模型 Profile 的非零
`max_concurrency` SHALL 覆盖该默认值。该设置 SHALL 继续与 429 冷却和 AIMD 自适应并发共同生效。

#### Scenario: 全局默认与 Profile 覆盖

- **WHEN** 部署配置 `[model].max_concurrency = 2`，且某 Profile 未设置并发上限
- **THEN** 该 Profile 的静态并发上限为 `2`
- **AND** 另一个设置 `max_concurrency = 4` 的 Profile 使用 `4`

#### Scenario: 配置缺省

- **WHEN** 配置文件和 Profile 都没有设置并发上限
- **THEN** 不启用静态并发上限，仅保留现有 429 冷却与 AIMD 行为
