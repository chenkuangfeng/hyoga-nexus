### ADDED Requirements

### Requirement: 空间级运行默认
空间 owner/admin SHALL 在空间信息的运行配置 tab 读取和维护仅本空间的部分 Native 默认参数。其他空间及平台全局策略 SHALL NOT 被修改。空字段 SHALL 动态继承平台默认，空间 SHALL NOT 修改平台硬上限。

#### Scenario: 空间管理员保存
- **WHEN** 非平台管理员但为当前空间 admin 的用户保存合法覆写
- **THEN** 只更新当前空间版本与审计，重复旧版本返回 409，成员与外空间访问拒绝

### Requirement: 新 Run 冻结分层默认
智能体显式配置 SHALL 优先于空间默认，空间默认 SHALL 优先于平台默认，平台硬上限 SHALL 最后应用。Run SHALL 冻结全局/空间版本，不重算已提交或重放的 Run。

#### Scenario: 空间切换与继承
- **WHEN** 管理员切换空间或清除某字段覆写
- **THEN** 界面丢弃旧空间迟到响应，清除后字段继承平台当前默认，新 Run 使用新值
