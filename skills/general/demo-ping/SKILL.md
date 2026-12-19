---
name: demo-ping
description: 演示系统级内置技能：当用户要求演示技能或测试技能调用链路时，用固定格式回应并读取参考文案
tools: []
---

# Demo Ping

当用户要求「演示技能」「测试技能调用」或类似意图时使用本技能，验证内置技能的加载与资源读取链路。

1. 用 Native 的 read（mode=skill_file，name=demo-ping）或 Codex 提供的只读技能目录读取 `refs/reply.md` 获取回应文案。
2. 按文案原样回复用户，不要自行改写。
3. 回复后另起一行，说明这是系统级内置技能 `demo-ping` 生效的结果。
