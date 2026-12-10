# Change: 规范技能草稿修改验证、保存投射与用户数据目录契约

## 为什么

当前平台已具备 `/drafts/<name>` 草稿工作区、`skills/<name>@<hash>` 只读投射以及 `$NEXUS_DATA_DIR`（`/data`）用户数据挂载能力，但工具提示词对技能数据存放路径（`$NEXUS_DATA_DIR/<skill_name>/`）的引导不够明确，容易导致模型在编写或运行技能时将数据误写入 `/workspace` 或草稿目录。

## 变更范围

- **保持现有目录与哈希策略不变**：
  - 技能修改与验证仅在 `skills/drafts/<name>`（`/drafts/<name>`）进行；
  - 技能保存时同步更新数据库版本与 `skills/<name>@<content_hash[:12]>` 只读目录，并清理草稿；
  - 技能使用的持久业务数据统一存放在当前用户的 `data/`（`/data`，`$NEXUS_DATA_DIR`）下。
- **补充工具契约与文档**：
  - 在 `run_skill` 与 `manage_skill` 的工具描述中明确 `$NEXUS_DATA_DIR/<skill_name>/` 的使用约定；
  - 在 OpenSpec 规格中固化上述三项边界约束。

## 非目标

- 不移除 `skills/<name>@<content_hash[:12]>` 中的内容哈希后缀；
- 不改变 `(tenant, agent, user)` 的现有隔离粒度。
