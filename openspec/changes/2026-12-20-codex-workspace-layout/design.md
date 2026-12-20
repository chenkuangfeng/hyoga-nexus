# 设计

## 现状与问题

| 资源 | 当前路径 | 问题 |
| --- | --- | --- |
| 业务工作区 | `tenants/<tenant_dir>/agents/<agent_dir>/users/<user_dir>/{home,data,skills,sessions}` | 命名统一，符合 `workspace-agent-layout` |
| Codex 用户状态 | `.codex_homes/<tenant_uuid>/users/<principal_uuid>/` | 隐藏根目录、UUID 命名，不在布局规格与回收主路径内 |
| Native 技能投影 | `.../users/<user>/skills/<name>@<hash12>/` | 供沙箱 `/skills` 与 `/drafts` 只读/可写挂载 |
| Codex 原生终端技能 | 临时 `nx-skills-*` 目录（`codex_mount.py`） | 第二套发布实现，生命周期与其他技能投影不同 |
| Codex 平台技能 | `toolbox` 数据库读取 | 与落盘投影并存，但访问面不同，容易误解 |

`codex_skills.py` 的 `run_skill` 已经复用 Native 沙箱与 `skills/` 投影；原生终端挂载是唯一绕过共享投影的路径。

## 目标布局

```text
<workspace_root>/
├── runtime/
├── artifacts/
└── tenants/<tenant_dir>/
    ├── users/<user_dir>/codex/              # 用户级 Codex 状态（原 .codex_homes）
    │   ├── home/                            # HOME
    │   ├── config.toml
    │   ├── threads/                         # rollout
    │   └── tmp/
    └── agents/<agent_dir>/users/<user_dir>/
        ├── home/
        ├── data/{tmp}/
        ├── skills/
        │   ├── drafts/<name>/
        │   └── <name>@<hash12>/             # Native 与 Codex 共用
        └── sessions/<session_dir>/{workspace,outputs}
```

- 会话、私有技能、HOME 和 data 继续按智能体隔离；`sessions.workspace_dir_name` 的唯一约束本来就是用户级，保留现有目录层级不影响唯一性。
- Codex 线程按 `(tenant, user)` 共享，放在 `tenants/<tenant>/users/<user>/codex`，不放进 `agents/`，避免同一用户按智能体重复线程。
- `codex` 加入布局保留名，显示名分配不得产生冲突。

## 路径模块

新增 `nexus_platform/workspace_layout.py`，集中提供：

- `tenant_root()`、`user_root()`、`agent_user_root()`；
- `codex_home(tenant_dir, user_dir)`；
- `skill_workspace(tenant_dir, agent_dir, user_dir)`；
- `session_paths(tenant_dir, agent_dir, user_dir, session_dir)`；
- `remove_user_workspace()`、`remove_session_workspace()` 与旧路径探测。

Worker、Sandbox 与 Platform 删除逻辑只调用该模块，不再各自拼 `root / "tenants" / ...`。`workspace_names.resolve_workspace_dirs` 继续负责持久化名称，新增用户级目录名解析。

## 技能物料化

- 抽出共享 `SkillProjector`（基于 `nexus_sandbox.skills.project`），按内容哈希原子落盘到 `agents/<agent>/users/<user>/skills/<name>@<hash12>/`。
- Codex 原生终端不再从数据库重复发布整套技能；改为从共享投影构建按 Run 过滤的视图（源文件硬链接或只读绑定 + 链接），保留现有规则：带依赖清单或无可执行解释器的技能不向原生终端暴露 `scripts/`。
- 视图放在 `<workspace_root>/runtime/skill_views/<run_id>/`（与工作区同一文件系统，便于硬链接）并在 Run 结束时回收；不把视图写入 `CODEX_HOME`，也不加入沙箱可写根。
- `SkillMount` 只保留 bwrap 命令组装、解释器探测、只读属性检查和视图过滤，不再包含从数据库写入技能文件的逻辑。
- `toolbox` 保持数据库检索/加载/审批，不参与文件物化。

## 迁移与回滚

新增 `python -m nexus_worker.workspace_migrate [--dry-run]`：

1. 读取数据库，把 `.codex_homes/<tenant_uuid>/users/<principal_uuid>` 解析成 `tenant_dir` / `user_dir`。
2. 目标存在时比对后跳过；目标为空或不存在时原子移动（同盘 rename，跨盘复制后校验）。
3. 无法解析的目录保留并报告，不猜测。
4. 回滚保留旧目录副本，直到人工确认。

运行期回退：新路径不存在且旧路径存在时继续使用旧路径并记录一次告警；删除逻辑同时检查两处。迁移完成并观察一个发布周期后删除回退代码。

## 兼容与风险

- 线程绑定只存 `thread_id` 与 rollout 内容无关，移动 `CODEX_HOME` 不需要数据库迁移；文件登录的 `auth.json` 随目录移动。
- 共享 `skills/` 目录可能包含同一智能体历史版本的投影，现有 Native 行为已如此；不同智能体的目录仍然独立，不扩大可见范围。
- Codex CLI 可能写入绝对路径缓存；迁移前停止 Worker 并排空 Run，迁移后首次启动由 CLI 重建缓存。
- 删除逻辑必须同时覆盖新旧路径，避免迁移期重复占盘或删除失败。

## 备选方案

- **会话也扁平到用户级**：目录更短，但私有技能与 HOME 仍需智能体命名空间；收益有限，已按用户决定保留现层级。
- **Codex 主目录放到 `agents/<agent>/users/<user>`**：会按智能体复制线程，违背用户级共享语义。
- **复用 Native `home/` 作为 Codex HOME**：混合沙箱 dotfiles、CLI 配置和认证，扩大可写面。
