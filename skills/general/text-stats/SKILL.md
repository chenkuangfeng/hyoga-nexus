---
name: text-stats
description: 统计一段文本的字符数、单词数与行数，用于检查文章长度是否符合要求
tools: [run_skill]
---

# 文本统计

当用户需要知道一段文本的长度时使用本技能。

1. 如果不确定统计口径，用 Native 的 read（mode=skill_file，name=text-stats）或 Codex 返回的只读根目录读取 `refs/usage.md`。
2. Native 使用 shell，参数为 `{"mode":"skill_script", "name": "text-stats", "script": "scripts/count.py", "stdin": "<待统计的文本，原样放入>"}`。Codex 只在 load 返回可执行状态时，使用原生 Shell、返回的解释器和根目录运行 scripts/count.py。不可执行时说明原因。文本通过标准输入传入，不要自行转义，也不要把它放进命令行参数。
3. 脚本输出 JSON，包含 `characters`、`words`、`lines` 三项。用这三项回答用户，不要自行估算。
4. 文本超过 20000 字符时，告知用户需要分段统计，不要截断后直接报告结果。
