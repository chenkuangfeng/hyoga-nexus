"""选择 Codex 线程。只有确认旧记录不可恢复时才尝试替换。"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nexus_core.runtime import CancellationTokenPort, RuntimeFault

from .client import AsyncCodexAppServerClient, CodexAppServerError
from .errors import missing_thread
from .projector import extract_thread_id

if TYPE_CHECKING:
    from .adapter import CodexSessionBindingPort, CodexSessionBindingState


async def prepare_thread(
    client: AsyncCodexAppServerClient, port: CodexSessionBindingPort, binding: CodexSessionBindingState,
    *, cwd: str, developer_instructions: str, read_only: bool, model: str | None,
    provider: str | None, token: CancellationTokenPort, timeout: float,
    base_instructions: str | None = None, permission_profile: str | None = None,
) -> tuple[str, bool]:
    """返回线程 ID 与是否沿用历史。策略、ID 或绑定不一致时拒绝启动 Turn。"""
    base: dict[str, Any] = {"cwd": cwd}
    if read_only:
        base["approvalPolicy"] = "never"
        if not permission_profile:
            base["sandbox"] = "read-only"
    # 空串显式移除默认基础指令，None 保留 CLI 默认值。
    if base_instructions is not None:
        base["baseInstructions"] = base_instructions
    if developer_instructions:
        base["developerInstructions"] = developer_instructions
    if model:
        base["model"] = model
    if provider:
        base["modelProvider"] = provider

    async def request(method: str, target: str | None = None) -> str:
        params = dict(base)
        if method != "thread/fork":
            params["personality"] = "none"
        if target:
            params["threadId"] = target
        response = await client.request(method, params, timeout=timeout, token=token)
        if permission_profile:
            profile = response.get("activePermissionProfile")
            if not isinstance(profile, dict) or profile.get("id") != permission_profile:
                raise RuntimeFault("runtime_capability_unavailable", details={"reason": "workspace_permissions"})
        if read_only:
            policy = response.get("sandbox")
            if (not isinstance(policy, dict) or policy.get("type") != "readOnly"
                    or policy.get("networkAccess", False) is not False
                    or response.get("approvalPolicy") != "never"):
                raise RuntimeFault("runtime_unavailable")
        identity = extract_thread_id(response)
        if not identity:
            raise RuntimeFault("runtime_error")
        return identity

    parent = binding.pending_fork_from_thread_id
    target = parent or binding.external_thread_id
    if target:
        try:
            identity = await request("thread/fork" if parent else "thread/resume", target)
        except CodexAppServerError as exc:
            if not missing_thread(exc, target):
                raise
        else:
            if parent:
                if identity == parent:
                    raise RuntimeFault("runtime_error")
                await port.save(identity, forked_from=parent)
            else:
                if identity != target:
                    raise RuntimeFault("runtime_error")
                await port.confirm()
            return identity, True

    identity = await request("thread/start")
    await port.save(identity)
    return identity, False
