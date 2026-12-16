"""Approval bridge between ``codex app-server`` server requests and Nexus approvals (roadmap 4.4).

Security invariants:
1. ``item/permissions/requestApproval`` (sandbox escalation outside ``workspace-write`` or extra
   network permissions) is ALWAYS declined with an empty permission grant.
2. Session-remembered grants (``ActionGrantRecord``) are enforced in Nexus on every request; we
   NEVER send ``"acceptForSession"`` to Codex so revoking a session grant in Nexus takes effect
   immediately on the very next command or file change.
3. Argument guard findings with ``CRITICAL`` severity hard-decline without prompting the user;
   ``HIGH`` findings force ``reason="guard"`` (which cannot be remembered for the session).
"""
from __future__ import annotations

import json
from typing import Any, Protocol

from nexus_core.runtime import CancellationTokenPort, RuntimeFault, ToolCall

from .client import AsyncCodexAppServerClient
from .projector import NEXUS_PLATFORM_MCP_SERVER, deterministic_call_id


def is_token_cancelled(token: CancellationTokenPort) -> bool:
    """Non-throwing check built strictly on ``CancellationTokenPort.check()``."""
    try:
        token.check()
        return False
    except RuntimeFault:
        return True


class CodexApprovalBridgePort(Protocol):
    """Host-provided approval and guard operations (implemented in ``nexus_worker``)."""

    @property
    def tool_access(self) -> str:
        """Agent tool access mode: ``"read_only"`` | ``"standard"`` | ``"strict"``."""
        ...

    def scan_command(self, command: str) -> tuple[str | None, list[dict[str, Any]]]:
        """Run parameter guard rules against ``command``; return ``(max_severity, serialized_rules)``."""
        ...

    async def record_guard_finding(
        self,
        call: ToolCall,
        rules: list[dict[str, Any]],
        *,
        blocked: bool,
    ) -> None:
        """Emit ``tool.guard_finding`` / audit when guard rules match."""
        ...

    async def check_grant(self, call: ToolCall) -> bool:
        """True if an active ``ActionGrantRecord`` covers ``call`` (and audits ``approval.grant_used``)."""
        ...

    async def await_decision(
        self,
        call: ToolCall,
        *,
        reason: str,
        risk: str,
        rules: list[dict[str, Any]],
        token: CancellationTokenPort,
    ) -> str:
        """Persist ``waiting_approval`` and wait in-flight for ``"approved" | "rejected" | "cancelled"``."""
        ...


COMMAND_APPROVAL_METHODS = frozenset({
    "item/commandExecution/requestApproval",
    "execCommandApproval",
})
FILE_CHANGE_APPROVAL_METHODS = frozenset({
    "item/fileChange/requestApproval",
    "applyPatchApproval",
})


async def handle_codex_server_request(
    client: AsyncCodexAppServerClient,
    request: dict[str, Any],
    *,
    bridge: CodexApprovalBridgePort,
    pending_file_changes: dict[str, str],
    default_cwd: str,
    token: CancellationTokenPort,
) -> str | None:
    """Handle one server-initiated JSON-RPC request from ``codex app-server``.

    Returns ``"cancelled"`` when a pending approval was aborted due to Run cancellation so the
    caller can immediately issue ``turn/interrupt``; otherwise returns ``None``.
    """
    rid = request.get("id")
    method = str(request.get("method") or "")
    params = request.get("params") if isinstance(request.get("params"), dict) else {}

    if method in COMMAND_APPROVAL_METHODS:
        decision = await _decide_command_approval(params, bridge=bridge, default_cwd=default_cwd, token=token)
        await client.respond(rid, {"decision": decision})
        return "cancelled" if decision == "cancel" else None

    if method in FILE_CHANGE_APPROVAL_METHODS:
        decision = await _decide_file_change_approval(
            params, bridge=bridge, pending_file_changes=pending_file_changes, token=token
        )
        await client.respond(rid, {"decision": decision})
        return "cancelled" if decision == "cancel" else None

    if method == "item/permissions/requestApproval":
        # Never allow sandbox / filesystem / network privilege escalation beyond workspace-write.
        await client.respond(rid, {"permissions": {}})
        return None

    if method == "mcpServer/elicitation/request":
        server_name = str(params.get("serverName") or "")
        action = "accept" if server_name == NEXUS_PLATFORM_MCP_SERVER else "decline"
        await client.respond(rid, {"action": action, "content": None, "_meta": None})
        return None

    await client.respond_error(rid, code=-32601, message=f"Unsupported server request method: {method}")
    return None


async def _decide_command_approval(
    params: dict[str, Any],
    *,
    bridge: CodexApprovalBridgePort,
    default_cwd: str,
    token: CancellationTokenPort,
) -> str:
    if is_token_cancelled(token):
        return "cancel"
    if bridge.tool_access == "read_only":
        return "decline"

    item_id = str(params.get("itemId") or params.get("callId") or "")
    approval_sub_id = str(params.get("approvalId") or "")
    command = str(params.get("command") or "")
    if not command and isinstance(params.get("parsedCmd"), list):
        command = " ".join(str(part) for part in params["parsedCmd"])
    cwd = str(params.get("cwd") or default_cwd)
    reason_hint = str(params.get("reason") or "")

    args_payload: dict[str, Any] = {"command": command, "cwd": cwd}
    if reason_hint:
        args_payload["reason"] = reason_hint
    call_key = f"{item_id}:{approval_sub_id}" if approval_sub_id else item_id
    call = ToolCall(
        id=deterministic_call_id("exec_approval", call_key),
        name="exec_command",
        arguments=json.dumps(args_payload, ensure_ascii=False, sort_keys=True),
    )

    max_severity, rules = bridge.scan_command(command)
    if rules:
        await bridge.record_guard_finding(call, rules, blocked=(max_severity == "CRITICAL"))
    if max_severity == "CRITICAL":
        return "decline"

    prompt_reason = "guard" if max_severity == "HIGH" else "policy"
    risk = "destructive" if max_severity == "HIGH" else "write"

    if prompt_reason == "policy" and await bridge.check_grant(call):
        return "accept"

    outcome = await bridge.await_decision(call, reason=prompt_reason, risk=risk, rules=rules, token=token)
    if outcome == "approved":
        # Deliberately "accept" (single call), NEVER "acceptForSession" — see module docstring.
        return "accept"
    if outcome == "cancelled":
        return "cancel"
    return "decline"


async def _decide_file_change_approval(
    params: dict[str, Any],
    *,
    bridge: CodexApprovalBridgePort,
    pending_file_changes: dict[str, str],
    token: CancellationTokenPort,
) -> str:
    if is_token_cancelled(token):
        return "cancel"
    if bridge.tool_access == "read_only":
        return "decline"

    item_id = str(params.get("itemId") or params.get("callId") or "")
    grant_root = params.get("grantRoot")
    # Any request attempting to grant write access to an extra root outside the workspace is refused.
    if isinstance(grant_root, str) and grant_root.strip():
        return "decline"

    summary = pending_file_changes.get(item_id) or "workspace file changes"
    reason_hint = str(params.get("reason") or "")
    args_payload: dict[str, Any] = {"summary": summary}
    if reason_hint:
        args_payload["reason"] = reason_hint

    call = ToolCall(
        id=deterministic_call_id("patch_approval", item_id),
        name="apply_patch",
        arguments=json.dumps(args_payload, ensure_ascii=False, sort_keys=True),
    )

    if await bridge.check_grant(call):
        return "accept"

    outcome = await bridge.await_decision(call, reason="policy", risk="write", rules=[], token=token)
    if outcome == "approved":
        return "accept"
    if outcome == "cancelled":
        return "cancel"
    return "decline"
