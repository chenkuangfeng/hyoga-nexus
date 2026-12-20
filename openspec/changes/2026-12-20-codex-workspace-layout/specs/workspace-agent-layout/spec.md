## MODIFIED Requirements

### Requirement: 工作区顶层与业务目录布局
平台 MUST 保留 `runtime/` 与 `artifacts/` 两个顶层目录，在运行基础设施内管理系统技能与临时视图。业务用户根为 `tenants/<tenant_dir>/users/<user_dir>/`。其下只有 `.codex/` 保存完整用户级 Codex 状态，`home/`、`data/`、`skills/`、`sessions/` 各自按 `<agent_dir>/` 划分。名称使用持久化映射。

#### Scenario: 首次运行与改名
- **WHEN** 在空工作区运行两个智能体并修改显示名
- **THEN** 已分配路径不变，不创建中间 agents 目录，不扫描历史目录，其他用户与空间的资源不可见

### Requirement: 会话目录懒创建与空目录清理
会话 MUST 定位到用户根下的 `sessions/<agent_dir>/<session_dir>/{workspace,outputs}`，两种运行时复用相同会话路径与产物登记规则。

#### Scenario: 纯对话与临时工作目录
- **WHEN** CLI 启动需要临时 cwd 或本轮未产生文件
- **THEN** 平台按需建目录，登记产物后仅回收空目录，保留有效文件、草稿和其他会话

### Requirement: 技能保存投射与加载一致性
平台 MUST 将 ready 私有版本只读投射到用户根下的 `skills/<agent_dir>/<name>@<hash12>/` 并清理对应草稿镜像。保存变更与回滚使相关技能快照和预热缓存失效，安装中与构建失败返回明确状态。

#### Scenario: 只读加载与执行
- **WHEN** Native 加载技能后请求执行脚本
- **THEN** 加载仅返回正文、版本标识与资源清单，不自动挂载到终端。执行复核授权后使用指定版本

### Requirement: 技能草稿区 `/drafts` 独立挂载与双向同步
获授权的草稿工具 MUST 将 `/drafts` 映射到用户根下的 `skills/<agent_dir>/drafts/`，保持与只读 `/skills` 分离。

#### Scenario: 草稿编辑和保存
- **WHEN** 用户在 Docker、bwrap 或 Local 通过 `NEXUS_SKILL_DRAFTS_DIR` 编辑新草稿或从已保存版本复制的草稿
- **THEN** 管理和保存前自动校验同步，忽略临时缓存，执行扫描、审批与版本发布。空会话回收不得清理草稿

### Requirement: 技能工作区独立于执行环境与终端工具组
技能草稿同步与版本投影 MUST 通过独立的 SkillWorkspace 按技能归属选择目录，草稿只使用当前智能体的私有目录，不依赖通用终端或容器是否启用。

#### Scenario: 未创建执行环境
- **WHEN** 加载或保存带附属文件的技能
- **THEN** 可构建持久投影，不泄露宿主路径。执行脚本及依赖构建使用智能体指定的执行档位

## ADDED Requirements

### Requirement: 用户级 Codex 状态与回收
平台 MUST 为每个空间内的每位用户分配独立完整的 `.codex/`，不拆分 CLI 内部布局，不把用户根或凭据目录作为业务挂载。线程访问以授权绑定为准。

#### Scenario: 并发与删除
- **WHEN** 同一用户的两个智能体并发运行，随后删除一个会话或永久删除一个智能体
- **THEN** 仅回收所属文件和绑定线程，不删除共享状态。归档不做物理清理，成员移除在撤权和停止执行后只回收该空间内该用户资源

### Requirement: 按 Run 授权的技能视图
平台执行端 MUST 复用同一份已验证的版本投影，仅暴露当前 Run 获授权的文件。Codex 原生模式不得注册平台技能。

#### Scenario: 缓存复用与撤权
- **WHEN** Native 内部调用与 Codex 平台集成模式的 MCP 请求先后使用不同授权集合
- **THEN** 命中缓存仍校验完整摘要，不暴露未授权的当前或历史版本。撤权时停止受影响执行，回收视图不影响其他 Run

#### Scenario: 平台执行与 Codex 隔离
- **WHEN** Codex 通过 MCP 加载技能、读取参考资料或请求执行脚本
- **THEN** Codex 不挂载平台技能、草稿、依赖或执行视图。只读调用无需创建视图，脚本只经授权的 run_skill 在平台执行，缺少环境时明确拒绝

### Requirement: 系统、空间和私有技能分层存储
平台 MUST 根据数据库中的技能归属选择持久投影位置。系统内置版本位于 `runtime/skills/`，空间版本位于 `tenants/<tenant_dir>/skills/`，私有版本位于用户根的 `skills/<agent_dir>/`。每个作用域内同一技能内容版本只有一份持久投影，不向用户目录复制共享版本。

#### Scenario: 多用户与多 Worker 并发首次加载
- **WHEN** 两个空间的多个用户并发执行同一内置版本，同一空间的多个智能体同时执行同一空间版本
- **THEN** 共生成一份全局投影和一份来源空间投影，文件清单完整。只读视图仅包含获授权版本，不支持绑定的后端只可使用随 Run 回收的临时副本

#### Scenario: 同名技能与执行数据
- **WHEN** 同名技能来自不同作用域，或多个用户执行同一共享技能
- **THEN** 来源和版本独立解析，代码及依赖只读。持久数据写入调用方的 `data/<agent_dir>/skills/<skill_id>/`，临时文件按 Run 隔离，草稿和执行数据不进入共享投影

#### Scenario: 升级、停用与回收
- **WHEN** 发布新版本、某空间停用内置技能或移除成员
- **THEN** 新 Run 按授权和绑定选择版本，不覆盖活跃版本，不影响其他空间。回收前必须复核版本引用与运行租约，用户清理不得删除共享投影
