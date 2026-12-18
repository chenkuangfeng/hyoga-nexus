---
name: skill-creator
description: 创建或修改可复用的个人技能，在用户确认后保存为平台版本
tools: [manage_skill, save_skill]
---

明确触发条件、预期输入和可验证结果。优先用简短步骤，仅在需要确定性计算时添加脚本。
通过 tool_search 查找未显示的 manage_skill 和 save_skill。缺少授权时说明缺少的能力。

新建用 manage_skill 的 create 操作，skill_md 示例为

```markdown
---
name: weekly-summary
description: 将本周工作记录整理为周报
---
按成果、风险和下周计划归类。缺失信息标记为待补充。
```

修改前用 view 阅读原稿，再用 patch 修改。附件放在 references/ 或 scripts/ 等允许目录。
展示草稿要点、附件和执行风险。只有用户要求保存时才调用 save_skill，等待平台确认。
区分已创建草稿、构建中和版本可用。不要在本机技能目录创建副本。
