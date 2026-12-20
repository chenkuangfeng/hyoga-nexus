## MODIFIED Requirements

### Requirement: 工作区顶层与业务目录布局
平台 MUST 保持 `runtime/` 与 `artifacts/` 的职责及布局。业务用户根为 `tenants/<tenant_dir>/users/<user_dir>/`。其下只有 `.codex/` 保存完整用户级 Codex 状态，`home/`、`data/`、`skills/`、`sessions/` 各自按 `<agent_dir>/` 划分。名称使用持久化映射。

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
技能草稿同步与版本投影 MUST 通过独立的 SkillWorkspace 操作当前智能体技能目录，不依赖通用终端或容器是否启用。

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
平台 MUST 复用同一份已验证的版本投影，仅暴露当前 Run 获授权的文件。Codex 原生模式不得注册平台技能。

#### Scenario: 缓存复用与撤权
- **WHEN** Native 与 Codex 自定义运行先后使用不同授权集合
- **THEN** 命中缓存仍校验完整摘要，不暴露未授权或历史版本。撤权时停止受影响执行，回收视图不影响其他 Run

#### Scenario: 终端脚本限制
- **WHEN** 技能要求平台沙箱、含依赖清单或缺少对应解释器
- **THEN** Codex 原生终端视图排除受限脚本，平台脚本只能经授权的 run_skill 执行
