## 设计
对照 Codex CLI 的 `## Skills` / `### Available skills` 分节：在 Native 有可用技能时输出简短触发与优先级规则（点名或匹配描述时先加载完整说明、用户明确指令优先、技能不授予权限）及 `- <name>: <description>` 列表，移除重复的 `action=load` / `read mode=skill_file` 参数教学。开启 `search_skills` 且条目超过 5 项时仅保留前 5 项并提示可通过技能搜索查看更多；无可用技能或独立首轮问候时不输出该块。
