# 设计文档：`/drafts` 技能草稿工作区与双向同步

## 1. 虚拟根目录与沙箱挂载

- `nexus_core.sandbox.VIRTUAL_ROOTS = ('/workspace', '/outputs', '/drafts')`。
- `nexus_sandbox.paths.resolve` 在校验 `VIRTUAL_ROOTS` 后额外校验 `root in roots`，保证未配置 `drafts` 的独立 `HostFileStore` 继续拒绝 `/drafts`。
- `HostFileStore` 新增可选参数 `drafts: Path | None = None`：传入时注册 `self.roots['/drafts'] = drafts`，配额统计对会话根（`/workspace` + `/outputs`）与 `/drafts` 分别计量；`collect_outputs` / `output_files` 仅扫描 `/outputs`。
- `SandboxManager.session` 传入 `drafts = skills / 'drafts'`：
  - **Docker**：`-v <drafts>:/drafts`（读写）、`-e NEXUS_SKILL_DRAFTS_DIR=/drafts`，`/skills` 保持 `:ro`；`config_id` 包含 `-drafts` 避免复用未挂载 `/drafts` 的旧容器；root 启动时将 `drafts` 设为 `65534:65534`、`0o700`。
  - **bwrap**：`--bind <drafts> /drafts`、`--setenv NEXUS_SKILL_DRAFTS_DIR /drafts`，`/skills` 保持 `--ro-bind`。
  - **Local**：`LocalExecutor.environment()` 注入 `NEXUS_SKILL_DRAFTS_DIR=<drafts绝对路径>`，`cwd="/drafts/..."` 自动解析至宿主机草稿目录。
- `SandboxSession.cleanup_empty()` 仅清理会话 `outputs/`、`workspace/`、`<session>/` 与空 `sessions/`，绝不触碰 `skills/drafts/`。

## 2. `/drafts/<name>/` ↔ 数据库草稿双向同步

- `nexus_sandbox.skills.read_draft(skills_dir, name) -> dict[str, str] | None`：
  - 若 `skills_dir / 'drafts' / name` 不存在或无有效文件返回 `None`；
  - 跳过符号链接、以 `.` 开头的隐藏文件/目录、`__pycache__` 及 `.pyc`/`.pyo`；
  - 校验仅允许 `SKILL.md` 及 `refs/`、`scripts/`、`assets/`、`templates/` 下的 UTF-8 文本文件，检查数量和字节上限；缺少 `SKILL.md` 或出现越界路径则抛出 `SandboxError('sandbox_skill_invalid', ...)`。
- `nexus_platform.skills.private.sync_from_workspace(db, tenant_id, user_id, name, files, viewed, *, agent_id)`：
  - 校验 `SKILL.md` 存在且 frontmatter `name == name`，校验附件路径与总大小；
  - 若已有 `SkillDraftRecord` 则原地更新 `skill_md`/`files`/`updated_at`（保留 `base_hash`）；
  - 若尚无草稿记录：若该智能体下已有未归档同名私有技能，则以当前版本 `content_hash` 作为 `base_hash` 创建草稿；否则作为新草稿（`base_hash=''`）创建；
  - 将 `name` 加入 `viewed`，保证直接在 `/drafts/<name>/` 编写后的 `manage_skill` / `save_skill` 流畅衔接。
- `RunServices.skill_manage` / `RunServices.skill_save`：
  - 执行前读取 `sandbox.read_skill_draft(name)` 并传入 `store`，先将磁盘最新改动同步入库再执行对应操作；
  - `manage_skill` 写回更新后的草稿镜像到 `/drafts/<name>/`；`save_skill` 发布成功后清理 `/drafts/<name>/` 并立即投射 `ready` 版本到 `skills/<name>@<hash前12位>/`。

## 3. 修改已有技能与工具指引

- `private.view` 从已保存私有技能复制出草稿时返回 `copied_from_skill=True`，`manage_skill` 响应中展示 `Draft directory: /drafts/<name> (copied from saved skill)`。
- 更新 `sandbox.py`（`_PATH`、`bash` 的 `cwd`）、`skills.py`（`manage_skill`、`save_skill`）和 `store.py`（`load_skill` 元数据提示），明确约束技能编写与修改在 `/drafts/<name>/` 中进行，禁止在 `/workspace` 中编写技能文件。
