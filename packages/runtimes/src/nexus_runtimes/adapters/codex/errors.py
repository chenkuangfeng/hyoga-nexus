"""Codex 错误分类。仅确认证据充分的线程缺失允许自动重建。"""
from .client import OVERLOAD_ERROR_CODE, CodexAppServerError

_AUTH_ERROR_HINTS = (
    "401 unauthorized",
    "unauthorized",
    "invalid_api_key",
    "incorrect api key",
    "authentication",
    "unauthenticated",
    "not authenticated",
    "please log in",
    "please login",
    "invalid_grant",
    "token_expired",
    "expired_token",
)


def classify_codex_error(message: str, stderr_lines: list[str], code: int | None = None) -> str:
    """将协议错误和脱敏诊断映射到平台稳定错误码。"""
    if code == OVERLOAD_ERROR_CODE:
        return "codex_overload"
    combined = (message + "\n" + "\n".join(stderr_lines)).lower()
    if any(hint in combined for hint in _AUTH_ERROR_HINTS):
        return "codex_authentication_failed"
    if "rate limit" in combined or "429" in combined or "too many requests" in combined:
        return "model_rate_limited"
    if "context length" in combined or "context_length_exceeded" in combined or "maximum context" in combined:
        return "model_context_exceeded"
    if "quota" in combined or "insufficient_quota" in combined:
        return "model_quota_exhausted"
    return "runtime_error"


def missing_thread(error: CodexAppServerError, thread_id: str) -> bool:
    """匹配明确包含目标线程的已知错误，未知协议或临时故障保留原绑定。"""
    return (error.code, error.message.strip()) in {
        (-32600, f"no rollout found for thread id {thread_id}"),
        (-32602, f"thread {thread_id} not found"),
        (-32602, f"parent {thread_id} missing"),
    }
