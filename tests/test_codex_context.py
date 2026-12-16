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
