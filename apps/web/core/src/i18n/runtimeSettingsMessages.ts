/** Shared space runtime settings; untranslated locales use English. */
export const runtimeSettingsZh = {
  "summaryModel": "摘要模型",
  "summaryModelHint": "可选，留空使用主模型整理历史上下文。",
  "followMainModel": "使用主模型",
  "spaceTitle": "运行配置",
  "spaceDescription": "本空间独立维护运行默认值，仅影响后续提交的任务。",
  "spacePriority": "智能体可覆盖回合数、运行时长、累计 Token、回答输出上限和压缩触发比例；其余使用本空间设置。已启动任务保持原配置。",
  "spaceDenied": "仅当前空间的 owner 或管理员可管理运行配置。",
  "spaceFailed": "无法加载当前空间运行配置，请重试。",
  "spaceSaved": "空间运行配置已保存",
  "save": "保存配置",
  "reload": "重新加载",
  "loading": "正在加载运行配置",
  "saveFailed": "保存失败，请检查权限并重试。",
  "conflict": "配置已被其他管理员修改。请重新加载后再编辑。",
  "invalid": "请检查数值范围及整数要求。",
  "invalidCompactionPercent": "请输入 1 到 100 之间的整数。",
  "follow": "跟随空间运行配置",
  "followHint": "开启后使用所属空间的运行默认值；关闭后可单独设置下方运行参数。",
  "explicitHint": "开启继承后，后续运行使用所属空间的默认值。",
  "inheritValue": "使用空间默认值",
  "fields": {
    "max_rounds": "最大模型回合数",
    "max_tokens": "累计 Token 上限（0 为不限制）",
    "max_output_tokens": "回答输出上限（Token）",
    "compaction_threshold_percent": "上下文压缩触发比例（%）",
    "max_seconds": "最大运行时长（分钟）",
    "model_timeout_seconds": "模型调用超时（秒）",
    "model_retries": "传输重试次数"
  },
  "help": {
    "compaction_threshold_percent": "预留输出空间后，估算输入达到剩余窗口的此比例时尝试压缩。默认 80%，可填 1–100。",
    "max_rounds": "一次模型响应算一个回合；最后一回合关闭工具并要求给出结论。",
    "max_tokens": "累计所有模型请求的输入与输出，包括摘要；0 关闭累计限制。",
    "max_output_tokens": "普通回答的输出上限，还会按窗口剩余空间下调；摘要按协议使用供应商默认值或必需回退值。",
    "max_seconds": "模型、工具和重试的总执行时间；等待用户或审批的时间不计入。",
    "model_timeout_seconds": "单次模型调用的等待时间；摘要各次尝试共用此截止时间，并受剩余运行时长约束。",
    "model_retries": "发生可重试的网络或供应商错误时，最多追加的传输尝试次数。"
  }
}

export const runtimeSettingsEn = {
  "summaryModel": "Summary model",
  "summaryModelHint": "Optional. Leave empty to summarize history with the main model.",
  "followMainModel": "Use main model",
  "spaceTitle": "Runtime settings",
  "spaceDescription": "Independent defaults for new tasks in this space.",
  "spacePriority": "Agents may override execution budgets and the compaction threshold. Timeout and retries follow this space. Existing Runs retain their snapshots.",
  "spaceDenied": "Only the current space owner or administrator can manage runtime settings.",
  "spaceFailed": "Unable to load this space’s settings. Retry.",
  "spaceSaved": "Space runtime settings saved",
  "save": "Save settings",
  "reload": "Reload",
  "loading": "Loading runtime settings",
  "saveFailed": "Unable to save. Check permissions and retry.",
  "conflict": "Another administrator changed these settings. Reload before editing.",
  "invalid": "Check the numeric ranges and integer requirements.",
  "invalidCompactionPercent": "Enter a whole number from 1 to 100.",
  "follow": "Follow space runtime settings",
  "followHint": "Use space defaults, or disable inheritance to override individual runtime values.",
  "explicitHint": "Enable inheritance to use space defaults for subsequent Runs.",
  "inheritValue": "Use space default",
  "fields": {
    "max_rounds": "Maximum model rounds",
    "max_tokens": "Cumulative token limit (0 disables)",
    "max_output_tokens": "Answer output token limit",
    "compaction_threshold_percent": "Context compaction threshold (%)",
    "max_seconds": "Maximum active duration (minutes)",
    "model_timeout_seconds": "Model timeout (seconds)",
    "model_retries": "Transport retries"
  },
  "help": {
    "compaction_threshold_percent": "Try compaction when estimated input reaches this share of the window after reserving output space. Default 80%, range 1–100.",
    "max_rounds": "One model response counts as one round. Tools are disabled on the final round.",
    "max_tokens": "Sums input and output across all model calls, including summaries. Zero disables this cumulative limit.",
    "max_output_tokens": "Caps ordinary answers and fits available context. Summaries use provider defaults or a protocol-required fallback.",
    "max_seconds": "Total active time for models, tools and retries; user and approval waits are excluded.",
    "model_timeout_seconds": "Deadline per model call. Summary attempts share this deadline and remaining Run time.",
    "model_retries": "Additional transport attempts for retryable network or provider failures."
  }
}
