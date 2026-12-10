# Design: 技能草稿、保存投射与用户数据目录

## 目录布局

```text
tenants/<tenant>/agents/<agent>/users/<user>/
├── skills/                          # 只读挂载为 /skills
│   ├── <name>@<content_hash[:12]>/  # 已保存版本（0o444 只读，原子 rename 落盘）
│   └── drafts/<name>/               # 读写挂载为 /drafts（$NEXUS_SKILL_DRAFTS_DIR）
├── data/                            # 读写挂载为 /data（$NEXUS_DATA_DIR）
│   ├── tmp/                         # $TMPDIR
│   └── <skill_name>/                # 技能持久业务数据分桶目录
└── sessions/<session>/
    ├── workspace/                   # /workspace
    └── outputs/                     # /outputs（$NEXUS_SKILL_OUTPUT_DIR）
```

## 关键交互

1. **草稿修改与验证**：通过 `manage_skill` 或直接在 `/drafts/<name>` 下编辑与调试，由 `SkillWorkspace.read_draft` / `sync_draft` 保持磁盘与 `SkillDraftRecord` 一致。
2. **保存同步投射**：`RunServices.skill_save` 在数据库提交新版本且 `build_state == 'ready'` 时，清理 `/drafts/<name>` 并调用 `SkillWorkspace.project` 写入 `skills/<name>@<content_hash[:12]>`。
3. **用户数据隔离**：沙箱统一注入 `NEXUS_DATA_DIR=/data`（`local` 档位下为 `users/<user>/data` 宿主机路径），工具描述引导模型与技能脚本将数据写入 `$NEXUS_DATA_DIR/<skill_name>/`。
