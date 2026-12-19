---
name: skill-creator
description: 创建或修改可复用的个人技能，完成后直接保存为个人版本
tools: [manage_skill, save_skill]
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

在 Native 中，正文与附件全部写完并检查后，调用 skill(action="save", name="<name>") 一次，直接保存个人版本。不要逐文件保存。

在 Codex 中使用原生创建器。通过 toolbox 的 call 动作调用 skill.import，参数 path 为本次创建的技能目录或用户明确指定的目录的相对路径。导入完成后根据返回结果判断是否已保存。

说明变更要点、附件和执行风险。无需另行询问是否保存。区分草稿、已保存待构建和已生效，保存失败时说明原因，禁止自动共享。
