"""Codex toolbox declarations: compact signatures, trimmed actions and run_skill separation."""
import asyncio
from types import SimpleNamespace

import pytest

from nexus_core.runtime import ToolDefinition
from nexus_worker.toolbox import (
    Toolbox, ToolboxArgumentError, ToolboxCallError, compact_signature, toolbox_definition,
)


def _tool(name, schema, description="Do the thing."):
    return ToolDefinition(name, description, schema)


def test_compact_signature_lists_required_and_optional_parameters():
    tool = _tool("search_knowledge", {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "kb_id": {"type": "string"},
            "limit": {"type": "integer"},
        },
        "required": ["query"],
    }, "Search knowledge bases by topic.")
    signature = compact_signature(tool)
    assert signature.startswith("search_knowledge(query*:string, kb_id?:string, limit?:integer)")
    assert signature.endswith("— Search knowledge bases by topic.")


def test_toolbox_description_is_scoped_to_authorized_tools_and_actions():
    offered = {
        "search_knowledge": _tool("search_knowledge", {
            "type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"],
        }, "Search knowledge bases."),
        "save_skill": _tool("save_skill", {
            "type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"],
        }, "Save a skill draft."),
    }
    definition = toolbox_definition(offered, skills=False, callable_tools=True)
    assert "search_knowledge(query*:string)" in definition.description
    assert "save_skill(name*:string)" in definition.description
    assert set(definition.parameters["properties"]["action"]["enum"]) == {"search", "call"}
    assert definition.parameters["properties"]["type"]["enum"] == ["tool"]
    assert "run_skill" not in definition.description


def test_toolbox_exposes_load_only_with_skill_authorization():
    offered = {"search_skills": _tool("search_skills", {"type": "object", "properties": {}})}
    definition = toolbox_definition(offered, skills=True, callable_tools=False)
    assert definition.parameters["properties"]["action"]["enum"] == ["search", "load"]
    assert definition.parameters["properties"]["type"]["enum"] == ["tool", "skill", "all"]
    assert "action=\"load\"" in definition.description


def test_run_skill_is_a_separate_tool_and_never_accepted_by_toolbox_call():
    """`run_skill` 只能经独立工具执行，`toolbox.call` 即使看到同名声明也拒绝转发。"""
    shell = _tool("run_skill", {"type": "object", "properties": {"name": {"type": "string"}},
                                "required": ["name"]})
    box = Toolbox.__new__(Toolbox)
    box.allowed, box.authoring = {"save_skill"}, {}
    with pytest.raises(ToolboxCallError) as caught:
        asyncio.run(box.invoke({"action": "call", "name": "run_skill",
                                "arguments": {"name": "demo", "script": "scripts/run.py"}},
                               {"run_skill": shell}))
    assert caught.value.code == "tool_not_allowed"


def test_run_skill_argument_errors_are_field_level_and_disabled_tool_is_refused():
    definition = _tool("run_skill", {
        "type": "object", "properties": {"name": {"type": "string"}, "script": {"type": "string"}},
        "required": ["name", "script"],
    })
    box = Toolbox.__new__(Toolbox)
    box.handler, box.run_skill_enabled = SimpleNamespace(definitions={"run_skill": definition}), True
    with pytest.raises(ToolboxArgumentError) as invalid:
        asyncio.run(box.invoke_run_skill({"name": "demo", "script": 3}))
    assert "script" in invalid.value.message

    box.run_skill_enabled = False
    with pytest.raises(ToolboxCallError) as disabled:
        asyncio.run(box.invoke_run_skill({"name": "demo", "script": "scripts/run.py"}))
    assert disabled.value.code == "tool_not_allowed"


@pytest.mark.parametrize("where", ["home", "workspace"])
def test_mcp_name_collision_rejected(tmp_path, where):
    """自有 MCP 与平台同名时拒绝合并，其他服务保持原样。"""
    from nexus_core.runtime import RuntimeFault
    from nexus_worker.codex import check_mcp_name

    home, work = tmp_path / "home", tmp_path / "work"
    root = home if where == "home" else work / ".codex"
    root.mkdir(parents=True)
    config = root / "config.toml"
    config.write_text('[mcp_servers.other]\ncommand = "fixture"')
    check_mcp_name(home, work)
    config.write_text('[mcp_servers.nexus]\ncommand = "fixture"')
    with pytest.raises(RuntimeFault) as error:
        check_mcp_name(home, work)
    assert error.value.details["reason"] == "codex_mcp_conflict"


@pytest.mark.parametrize("network,extra,approved", [
    (True, {}, True), (True, {}, False), (False, {}, True),
    (True, {"fileSystem": {"write": ["/"]}}, True),
])
def test_permission_request_never_exceeds_deployment(network, extra, approved):
    """仅将范围内的原生联网申请提交审批，批准限本轮，不接受混合提权。"""
    from unittest.mock import AsyncMock
    from nexus_runtimes.adapters.codex.approvals import handle_codex_server_request

    bridge = SimpleNamespace(network_allowed=network,
                             await_decision=AsyncMock(return_value="approved" if approved else "rejected"))
    client = SimpleNamespace(respond=AsyncMock())
    request = {"id": 1, "method": "item/permissions/requestApproval",
               "params": {"itemId": "item", "permissions": {"network": {"enabled": True}, **extra}}}
    asyncio.run(handle_codex_server_request(client, request, bridge=bridge, pending_file_changes={},
                                            default_cwd="/workspace", token=SimpleNamespace(check=lambda: None)))
    allowed = network and not extra
    assert bridge.await_decision.await_count == int(allowed)
    client.respond.assert_awaited_once_with(1, {"permissions": {"network": {"enabled": True}}, "scope": "turn"}
                                            if allowed and approved else {"permissions": {}})
