---
name: skill-creator
description: 创建或修改可复用的个人技能，交给用户预览并确认发布
tools: [manage_skill]
---

先明确触发条件、输入和可验证的输出。仅在需要确定性计算时添加脚本。技能不能授予工具权限。

在 Native 中用 write 将正文写入 /drafts/<name>/SKILL.md。目录名须与正文中的 name 一致。示例如下。

```markdown
---
name: weekly-summary
description: 将本周工作记录整理为周报
---
按成果、风险和下周计划归类。缺失信息标记为待补充。
```

修改已有技能前用 read 的 draft 模式读取原稿，再用 edit 的 old 和 new 精确替换。附件写入草稿的 refs/、scripts/ 等允许目录。Python 脚本附 requirements.txt，Node.js 脚本附 package.json。禁止写入凭据。

在 Codex 中使用原生创建器。仅当用户要求导入指定工作区目录时，使用 toolbox 的 call 动作调用 skill.import，参数 path 为该目录的相对路径。

展示变更要点、附件和执行风险。引导用户在个人技能页面预览并确认。草稿、构建中和已生效是不同状态，收到平台确认后才报告发布成功。
