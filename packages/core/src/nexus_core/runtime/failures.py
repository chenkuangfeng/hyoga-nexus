"""Safe failure diagnostics shared by execution and persistence; never carry exception text."""
from collections.abc import Mapping
import math

FAILURE_REASONS = frozenset({
    'max_seconds', 'max_rounds', 'max_tokens', 'max_errors', 'max_model_attempts',
    'input_tokens', 'request_tokens', 'tool_repeats', 'tool_failures', 'model_output_chars', 'model_response_bytes', 'model_tool_calls',
    'rapid_refill', 'fixed_context', 'context_summary_failed',
    'model_timeout', 'model_rate_limited', 'worker_shutdown', 'worker_lease_lost', 'worker_monitor_failed',
    'codex_buffer_overflow', 'codex_process_exited', 'codex_stream_closed', 'codex_turn_aborted',
    'codex_custom_mode_disabled', 'codex_skills_not_verified', 'codex_prompt_profile',
    'codex_prompt_resource', 'codex_global_agents', 'codex_skill_isolation',
})


def safe_failure_details(value: object) -> dict[str, str | int | float]:
    """Copy allowlisted reason and non-negative finite counters; discard all free text and unknown keys."""
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, str | int | float] = {}
    reason = value.get('reason')
    if isinstance(reason, str) and reason in FAILURE_REASONS:
        result['reason'] = reason
    if result.get('reason') in ('codex_stream_closed', 'codex_process_exited'):
        phase = value.get('phase')
        if isinstance(phase, str) and phase in ('initialize', 'thread', 'turn_start', 'turn'):
            result['phase'] = phase
        exit_code = value.get('exit_code')
        # POSIX 信号为负值，Windows 退出状态可能是无符号 DWORD。
        if type(exit_code) is int and -(2 ** 31) <= exit_code < 2 ** 32:
            result['exit_code'] = exit_code
        cause = value.get('diagnostic')
        if isinstance(cause, str) and cause in ('configuration', 'permission', 'disk_full', 'line_limit'):
            result['diagnostic'] = cause
    for key in ('used', 'limit'):
        number = value.get(key)
        if type(number) not in (int, float):
            continue
        try:
            if math.isfinite(number) and number >= 0:
                result[key] = number
        except OverflowError:
            pass  # Unrepresentable provider counters must not break failure reporting itself.
    return result


ERROR_DESCRIPTIONS = {
    'context_compaction_thrashing': '压缩后上下文连续被重新填满，已停止重复整理。请缩小工具读取范围或调整上下文窗口。',
    'summary_output_incomplete': '历史摘要输出被截断或未完成，已保留原历史并停止本次运行。请检查摘要输出上限。',
    'summary_output_too_large': '历史摘要超过容量上限，已保留原历史。请检查摘要输出与上下文配置。',
    'summary_not_smaller': '历史摘要未能缩小上下文，已保留原历史并停止重复整理。可缩小工具读取范围后继续。',
    'summary_above_budget': '摘要与近期消息仍超过输入预算，已保留原历史。请缩小读取范围或调整上下文配置。',
    'summary_snapshot_stale': '摘要生成期间历史版本已更新，本次候选未采用。请重新继续任务。原始记录仍保留，可按最新历史继续。',
    'no_older_exchange': '没有可安全压缩的较早完整交换，请缩小最新输入或工具结果。请按范围分页读取。',
    'protected_context_above_budget': '当前请求与最新工具交换已占满输入预算，请缩小工具读取范围。原始记录仍保留，可调整上下文窗口。',
    'summary_input_exceeds_window': '摘要材料无法在模型窗口内安全装配，已保留原历史。请检查摘要模型的窗口配置。',
    'summary_cooldown': '历史摘要处于失败冷却期，原历史仍保留。请稍后继续或调整上下文配置。',
    'summary_probe_in_progress': '另一次历史摘要正在执行，请稍后继续。原始记录仍保留，本次不会重复请求摘要模型。',
    'compaction_model_unavailable': '摘要模型不可用，已保留原历史。请检查模型配置与访问权限。确认配置后可重新继续任务。',
    'summary_budget_insufficient': '剩余运行预算不足以生成历史摘要，已保留原历史。请调整预算后继续任务。',
    'budget_exhausted': '运行预算已耗尽，但此记录没有保存具体预算项；请查看运行详情和当时的预算配置。',
    'interrupted': '运行被中断，但此记录没有保存具体中断来源；请按 Run ID 检查 Worker 日志和租约记录。',
    'worker_lease_expired': 'Worker 租约已过期，无法确认原执行是否完整结束；请检查 Worker 重启、进程退出和数据库连接记录。',
    'cancelled': '运行已收到取消请求并停止。',
    'model_timeout': '等待模型响应超时；请检查模型服务响应速度或调整单次模型调用超时。',
    'model_authentication_failed': '模型服务拒绝认证；请检查模型凭据是否有效及是否有访问权限。',
    'model_quota_exhausted': '模型服务的账户额度不足；请检查供应商账户额度。',
    'model_rate_limited': '模型服务限制了本次请求；请检查供应商限流与请求并发。',
    'model_provider_unavailable': '模型服务暂时不可用；请检查供应商状态与网络连接。',
    'model_request_rejected': '模型服务拒绝请求；请检查模型名称、请求参数和供应商支持的功能。',
    'model_response_failed': '模型服务返回失败响应；请检查供应商状态与模型请求记录。',
    'model_request_failed': '模型请求失败；请检查网络连接、模型地址及请求记录。',
    'model_context_exceeded': '请求超过模型上下文窗口，整理后仍无法容纳；请缩小输入或检查模型上下文配置。',
    'model_stream_invalid': '模型响应流不符合协议；请检查模型供应商协议配置与请求记录。',
    'model_response_unusable': '模型返回空白或不可用内容，恢复策略未能完成本次运行；请检查模型请求记录。',
    'model_output_exhausted': '模型把输出预算全部用于推理内容，未生成可用正文；请更换非推理模型或降低思考强度。',
    'model_content_filtered': '模型服务拦截了本次响应；请检查请求内容和供应商内容策略。',
    'model_content_rejected': '模型供应商的内容安全策略拒绝了本次请求；请开始新会话或移除相关内容后重试。',
    'tool_loop_detected': '工具调用重复且没有进展，运行已停止；请检查重复调用及任务指令。',
    'tool_repeated': '相同工具调用达到重复停止阈值；请检查工具结果和任务指令。',
    'tool_failure_limit': '同一工具连续失败达到停止阈值；请检查该工具的失败记录。',
    'runtime_timeout': '执行过程中的内部操作超时，但未触发 Run 活跃时长上限；请按 Run ID 检查 Worker 日志和基础服务连接。',
    'runtime_error': '运行时发生内部错误；请按 Run ID 检查 Worker 日志。',
    'runtime_not_configured': '没有可用的运行执行器；请检查 Worker 是否启动及 Runtime 配置。',
    'runtime_unavailable': '所选运行时当前未启用或本机执行环境不满足版本要求；请检查部署配置与运行时状态。',
    'runtime_capability_unavailable': '智能体绑定的资源或工具超出当前运行时支持或已验证的能力范围。',
    'codex_model_protocol_unsupported': '请更新 Worker 并确认模型使用 OpenAI Responses、Chat Completions 或 Anthropic Messages。',
    'codex_mcp_url_not_configured': '智能体绑定了平台工具，但本次运行无法挂载平台 MCP 工具面。',
    'codex_authentication_failed': 'Codex 运行时认证失败；请检查模型凭据或宿主机 Codex 登录状态。',
    'codex_overload': 'Codex 服务持续繁忙（过载重试已耗尽）；请稍后重试。',
    'runtime_budget_invalid': '运行预算配置无效；请检查智能体与全局运行配置的数值和约束。',
    'run_authorization_denied': '执行授权检查未通过，运行已停止；请检查账号、企业及资源权限。',
    'context_changed': '准备期间上下文来源或授权发生变化，无法安全继续；请刷新后重试。',
    'unknown_run_snapshot_version': '等待审批的运行快照版本不受支持，无法安全恢复；请重新发起任务。',
    'run_snapshot_config_changed': '审批等待期间运行配置已发生变化，与快照绑定不一致；请重新发起任务。',
}


def failure_message(code: str | None, details: object = None) -> str | None:
    """Generate a public Chinese explanation solely from stable codes and bounded diagnostics."""
    if not code:
        return None
    data = safe_failure_details(details)
    reason, used, limit = data.get('reason'), data.get('used'), data.get('limit')
    if reason == 'max_seconds' and isinstance(used, (int, float)) and isinstance(limit, (int, float)):
        return f'Run 活跃执行时长已耗尽：已用 {used / 60:.2f} 分钟，上限 {limit / 60:g} 分钟。请调整活跃时长预算或缩小任务。'
    labels = {'max_rounds': '模型回合数', 'max_tokens': 'Run 累计 Token', 'max_errors': '累计工具错误数',
              'max_model_attempts': '模型请求次数（含重试）', 'input_tokens': '下一次请求的输入 Token',
              'model_output_chars': '模型输出字符数', 'model_response_bytes': '模型响应字节数',
              'model_tool_calls': '单次响应工具调用数', 'request_tokens': '下一次模型请求所需 Token',
              'tool_repeats': '相同工具调用重复次数', 'tool_failures': '同一工具连续失败次数'}
    if reason in labels and used is not None and limit is not None:
        return f'{labels[reason]}达到或超过限制：已用/所需 {used:g}，上限/可用 {limit:g}。请检查运行详情及对应预算。'
    interruptions = {
        'worker_shutdown': 'Worker 正在关闭，执行已中断；请检查服务重启或停机记录，确认工具结果后重新发起任务。',
        'worker_lease_lost': 'Worker 已失去本次任务的执行租约，运行被中断；请检查 Worker 心跳、数据库连接和服务重启记录。',
        'worker_monitor_failed': 'Worker 的心跳或取消状态监测失败，运行被中断；请检查数据库和事件通道连接。',
        'codex_buffer_overflow': 'Codex 输出超过事件缓冲上限，运行已中断。请检查工具状态并缩小输出范围。',
        'codex_process_exited': 'Codex 子进程在返回回合终态前异常退出，执行已中断；请检查 Worker 日志与工具执行状态。',
        'codex_stream_closed': 'Codex 协议通道在回合结束前意外关闭，执行已中断；请检查命令输出与进程状态。',
        'codex_turn_aborted': 'Codex 回合被服务端中止，执行已中断；请检查上游响应或重新发起任务。',
    }
    if reason in interruptions:
        message = interruptions[reason]
        if 'phase' in data:
            message += f" 阶段 {data['phase']}。"
        if 'exit_code' in data:
            message += f" 子进程退出码 {data['exit_code']}。"
        return message
    if reason == 'model_timeout' and limit is not None:
        return f'单次模型调用超过 {limit:g} 秒；请检查模型服务响应速度或调整模型调用超时。'
    capability = {
        'codex_custom_mode_disabled': '部署未在 [codex] 中声明 custom_mode = true；请确认所装 CLI 已验证自定义提示词与 AGENTS.md 屏蔽后再开启。',
        'codex_skills_not_verified': '部署未在 [codex] 中声明 isolated_skills = true；请先完成技能隔离验收。',
        'codex_prompt_profile': '部署未配置 [codex].prompt_profile；自定义模式需要指定工具说明档案。',
        'codex_prompt_resource': '配置的提示词档案不存在或内容无效；请检查 [codex].prompt_profile 与适配器 resources 目录。',
        'codex_global_agents': '用户级 Codex 目录中存在全局 AGENTS.md 或 AGENTS.override.md，已拒绝启动；请清理后重试。',
        'codex_skill_isolation': 'CLI 报告了隔离目录之外的技能，严格隔离校验失败；请检查技能目录与 CLI 版本。',
    }
    if reason in capability:
        return capability[reason]
    return ERROR_DESCRIPTIONS.get(code, '运行失败，具体错误分类请查看错误码和运行详情；可按 Run ID 检查 Worker 日志。')
