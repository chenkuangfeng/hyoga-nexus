"""Codex 投影必须保留授权边界、完整工具交换和最新真实请求。"""
import pytest

from nexus_core.runtime import ContextBlock, ModelMessage, RuntimeFault, ToolCall
from nexus_core.runtime.context_assembly import RequestContextAssembler
from nexus_runtimes.adapters.codex.projector import project_input


def test_snapshot_roles_and_resume():
    snapshot = RequestContextAssembler().assemble((
        ContextBlock("agent", "agent", "system", "system_static", 1, "policy", trust="instructions"),
        ContextBlock("catalog", "plugin", "system", "system_catalog", 2, "catalog-data"),
        ContextBlock("plugin", "plugin", "user", "turn_tail", 3, "tail-data"),
    ), (ModelMessage("user", "old"), ModelMessage("assistant", "reply"),
        ModelMessage("user", "memory-data", context_source="memory:recall"),
        ModelMessage("user", "current")))
    plan = project_input(snapshot.messages, snapshot, 4096, 512)
    assert plan.instructions == "policy"
    assert "old" in plan.history and "reply" in plan.history
    for resumed in (True, False):
        inputs = [item["text"] for item in plan.turn(resumed)]
        assert inputs[-1] == "current" and inputs.count("current") == 1
        assert (plan.history in inputs) == (not resumed)
        assert all(text in inputs[-2] for text in ("memory-data", "catalog-data", "tail-data"))


def test_history_fits_whole_tasks():
    messages = (ModelMessage("user", "旧" * 500), ModelMessage("user", "next"),
                ModelMessage("assistant", "", (ToolCall("cid", "search", "{}"),)),
                ModelMessage("tool", "result", tool_call_id="cid"), ModelMessage("user", "当前"))
    plan = project_input(messages, None, 250, 50)
    assert "omitted" in plan.history and "旧" not in plan.history
    assert plan.history.count("cid") == 2 and "result" in plan.history
    with pytest.raises(RuntimeFault, match="budget_exhausted"):
        project_input(messages[:1], None, 250, 50)
    with pytest.raises(RuntimeFault, match="context_configuration_invalid"):
        project_input((ModelMessage("user", "tail", context_source="plugin"),), None, 250, 50)


@pytest.mark.parametrize("prompt, prior, compact, omit", [
    ("hi", (), True, True),
    (" 您好！", (), True, True),
    ("hi", (), False, False),
    ("hi，请查知识库", (), True, False),
    ("hi", (ModelMessage("user", "old"), ModelMessage("assistant", "reply")), True, False),
    ("帮我读技能", (ModelMessage("user", "hi"), ModelMessage("assistant", "你好")), True, False),
])
def test_compact_greeting_keeps_role_and_other_sources(prompt, prior, compact, omit):
    blocks = (
        ContextBlock("agent", "agent", "system", "system_static", 1, "role", trust="instructions"),
        ContextBlock("skills:catalog", "skills", "system", "system_catalog", 20, "skills-data"),
        ContextBlock("knowledge:catalog", "knowledge", "system", "system_catalog", 30, "kb-data"),
        ContextBlock("memory:resident", "memory", "system", "system_catalog", 35, "memory-data"),
        ContextBlock("plugin", "plugin", "user", "turn_tail", 40, "extra-data"),
    )
    snapshot = RequestContextAssembler().assemble(blocks, (*prior, ModelMessage("user", prompt)))
    plan = project_input(snapshot.messages, snapshot, 4096, 512, compact=compact)
    assert plan.instructions == "role" and plan.prompt == prompt
    assert "extra-data" in plan.references
    for marker in ("skills-data", "kb-data", "memory-data"):
        assert (marker in plan.references) == (not omit)


def test_customer_prompt_uses_only_authorized_sections_once():
    """业务资料进入基础文本，恢复和新线程都只提交一次本轮原文。"""
    from nexus_runtimes.adapters.codex.prompt import custom_base_instructions

    blocks = (
        ContextBlock("agent:instructions", "agent", "system", "system_static", 0, "经营分析", trust="instructions"),
        ContextBlock("channel:locale", "agent", "system", "system_static", 1, "Reply in zh-CN", trust="instructions"),
        ContextBlock("memory:resident", "memory", "system", "system_catalog", 2, "prefer tables"),
        ContextBlock("memory:recall", "memory", "user", "history_prefix", 3, "quarterly"),
        ContextBlock("knowledge:catalog", "knowledge", "system", "system_catalog", 4, "sales"),
        ContextBlock("skills:catalog", "skills", "system", "system_catalog", 5, "reports"),
    )
    snapshot = RequestContextAssembler().assemble(blocks, (ModelMessage("user", "生成报表"),))
    prompt = custom_base_instructions(blocks=blocks, operations=frozenset({"load_skill", "search_knowledge"}),
                                      automated=False, progress_hint=True, outputs_relative="sessions/test/outputs")
    assert all(prompt.count(value) == 1 for value in ("经营分析", "prefer tables", "quarterly", "sales",
                                                     "reports", "Reply in zh-CN", "Nexus MCP"))
    assert not any(word in prompt for word in ("Git", "Shell:", "apply_patch", "coding agent", "## Tools"))
    projection = project_input(snapshot.messages, snapshot, 4096, 512, base_instructions=prompt)
    for resumed in (True, False):
        assert projection.turn(resumed) == [{"type": "text", "text": "生成报表"}]
    automated = custom_base_instructions(blocks=blocks[:2], operations=frozenset(), automated=True,
                                          progress_hint=False, outputs_relative="sessions/test/outputs")
    assert "Shared workspace files are unavailable" in automated
    assert "sessions/test/outputs" in automated
    assert "MCP" not in automated and "project/" not in automated
