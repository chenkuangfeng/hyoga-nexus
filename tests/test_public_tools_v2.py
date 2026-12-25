"""公开工具名、子权限、挂载和新旧调用协议的边界。"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from nexus_core.native import BUILTIN_TOOL_NAMES
from nexus_core.native.public_tools import ACTIONS, BASE, INTERNAL
from nexus_core.runtime import RuntimeFault, ToolCall
from nexus_skills.versions import content_hash
from nexus_tools.builtins import builtins
from nexus_tools.public import PublicGateway, project_public
from nexus_worker.toolbox import Toolbox, ToolboxArgumentError, ToolboxCallError, snapshot


def gateway(*names):
    instance = PublicGateway.__new__(PublicGateway)
    instance.originals = {d.name: d for d in builtins().definitions() if d.name in names}
    instance.visible = {d.name for d in project_public(instance.originals)}
    return instance


def call(name, **params):
    return ToolCall("test", name, json.dumps(params))


def test_catalog_partition_and_modes():
    operations = [n for actions in ACTIONS.values() for n in actions.values()] + list(INTERNAL)
    assert len(set(operations)) == len(operations) == 38
    assert set(operations) == set(BUILTIN_TOOL_NAMES)
    assert len(BASE) == 8 and len(ACTIONS) == 16
    assert gateway().visible == set()
    assert gateway(*operations).visible == set(ACTIONS)
    for tool, actions in ACTIONS.items():
        for mode, operation in actions.items():
            g = gateway(operation)
            assert g.visible == {tool}
            key = "mode" if tool in {"shell", "read", "schedule"} else "action"
            params = {key: mode} if len(actions) > 1 else {}
            assert g.target(call(tool, **params)).name == operation
            if operation != tool:
                assert g.target(call(operation)) is None
            for other in actions.keys() - {mode}:
                assert g.target(call(tool, **{key: other})) is None


def test_scenarios_recomputed_after_revocation():
    g = gateway(*BUILTIN_TOOL_NAMES)
    live = dict(g.originals)

    async def offered():
        return live.values()

    g._offered = offered

    def select(query, **state):
        return {d.name for d in asyncio.run(g.select_turn((), state, [SimpleNamespace(role="user", content=query)]))}

    assert select("整理一下") == set(BASE)
    assert select("https://example.org") == set(BASE) | {"web_fetch"}
    assert select("文档", skill_operations=["read_memory"]) == set(BASE) | {"knowledge", "memory"}
    for name in ACTIONS["memory"].values():
        live.pop(name)
    assert select("记住", skill_operations=["read_memory"]) == set(BASE)


def test_scenario_tools_can_be_requested_by_name():
    g = gateway(*BUILTIN_TOOL_NAMES)

    async def offered():
        return g.originals.values()

    g._offered = offered

    def select(state):
        return {d.name for d in asyncio.run(
            g.select_turn((), state, [SimpleNamespace(role="user", content="整理一下")]))}

    state = {}
    assert "web_search" not in select(state)
    assert "`web_search`" in g.turn_hint and "`memory`" in g.turn_hint
    assert g.request_tools("I will use `web_search` and `memory` here.", state) == ("memory", "web_search")
    assert g.request_tools("Repeating `web_search`.", state) == ()
    assert {"memory", "web_search"} <= select(state)
    # 点名的普通正文或未授权名称不改动候选。
    assert g.request_tools("The memory of web search matters.", {}) == ()
    assert g.request_tools("`unknown_tool`", state) == ()


def test_draft_paths_route_to_manage_skill_without_sandbox():
    g = gateway("manage_skill")
    assert g.target(call("write", path="file", content="x")) is None
    assert g.target(call("read", mode="draft", path="/workspace/skill-drafts/foo/../bar")) is None
    assert g.target(call("read", mode="draft", path="/workspace/skill-drafts/foo/SKILL.md")).name == "manage_skill"
    assert gateway("write_file").target(call("write", path="/workspace/skill-drafts/foo/SKILL.md", content="x")) is None


def test_skill_projection_integrity_and_permissions(tmp_path):
    from nexus_core.sandbox import SandboxError
    from nexus_core.workspace import WorkspaceLayout
    from nexus_sandbox.skills import publish_view
    files = {"scripts/run.py": "print(1)"}
    digest = content_hash("skill", files)
    package = {"SKILL.md": "skill", **files}
    for user in ("Alice", "Bob"):
        layout = WorkspaceLayout(tmp_path, "space", user)
        view = tmp_path / "runtime/skill_views" / user
        publish_view(layout, view, "system", "test", digest, package, link=True)
        assert not layout.owner.exists()
        assert next(view.glob("*/SKILL.md")).samefile(next(layout.skills("system").glob("*/SKILL.md")))
    assert len([p for p in layout.skills("system").iterdir() if p.is_dir()]) == 1
    with pytest.raises(SandboxError):
        publish_view(layout, view, "system", "test", digest[:12] + "0" * 52, package, link=True)
    for scope in ("tenant", "private"):
        publish_view(layout, view.parent / scope, scope, "test", digest, package, link=False)
        assert not next(layout.skills(scope).glob("*/SKILL.md")).samefile(next(view.glob("*/SKILL.md")))
    with pytest.raises(SandboxError):
        publish_view(layout, view, "system", "test", digest, {**package, "SKILL.md": "changed"}, link=True)
    with pytest.raises(SandboxError):
        publish_view(layout, view, "system", "test", digest, {"../file": "bad"}, link=True)


def test_import_refuses_links_and_parent(tmp_path):
    root = tmp_path / "demo"
    root.mkdir()
    (root / "SKILL.md").write_text("---\nname: demo\ndescription: A safe test\n---\nSay hello.")
    assert snapshot(tmp_path, "demo")["name"] == "demo"
    for name in ("../demo", "/demo", "demo/..", ".", ".agents/skills/.hidden", ".agents/other/demo",
                 ".codex/skills/.system", ".codex/auth.json"):
        with pytest.raises(ValueError):
            snapshot(tmp_path, name, codex_home=tmp_path / "codex_home")
    (root / "other").symlink_to(root / "SKILL.md")
    with pytest.raises(ValueError):
        snapshot(tmp_path, "demo")


def test_import_supports_official_codex_and_agents_skill_dirs(tmp_path):
    workspace = tmp_path / "workspace"
    codex_home = tmp_path / "runtime" / ".codex"
    ws_skill = workspace / ".agents" / "skills" / "ws-demo"
    (ws_skill / "references").mkdir(parents=True)
    (ws_skill / "agents").mkdir(parents=True)
    (ws_skill / "SKILL.md").write_text("---\nname: ws-demo\ndescription: Workspace skill\n---\nSteps.\n")
    (ws_skill / "references" / "notes.md").write_text("ref notes\n")
    (ws_skill / "agents" / "openai.yaml").write_text("display_name: WS Demo\n")
    snap_ws = snapshot(workspace, ".agents/skills/ws-demo", codex_home=codex_home)
    assert snap_ws["name"] == "ws-demo"
    assert snap_ws["files"] == {"references/notes.md": "ref notes\n"}

    user_skill = codex_home / "skills" / "user-demo"
    (user_skill / "scripts").mkdir(parents=True)
    (user_skill / "SKILL.md").write_text("---\nname: user-demo\ndescription: User skill\n---\nRun.\n")
    (user_skill / "scripts" / "run.py").write_text("print('ok')\n")
    snap_user = snapshot(workspace, ".codex/skills/user-demo", codex_home=codex_home)
    assert snap_user["name"] == "user-demo"
    assert snap_user["files"] == {"scripts/run.py": "print('ok')\n"}

    # agents/ 下除 openai.yaml 外的其他未授权文件仍被拒绝。
    (ws_skill / "agents" / "extra.txt").write_text("nope")
    with pytest.raises(ValueError, match="unsupported file path"):
        snapshot(workspace, ".agents/skills/ws-demo", codex_home=codex_home)


def toolbox_for_rejection():
    from nexus_core.runtime import ToolDefinition
    schema = {"type": "object", "properties": {}}
    box = Toolbox.__new__(Toolbox)
    box.allowed, box.authoring = {"load_skill"}, {}
    return box, {"load_skill": ToolDefinition("load_skill", "Load.", schema),
                 "bash": ToolDefinition("bash", "Shell.", schema)}


@pytest.mark.parametrize("args", [
    {"action": "run"}, {"action": "read"}, {"action": "search", "name": "demo"},
    {"action": "load", "name": "demo", "arguments": {}},
])
def test_mcp_rejects_invalid_arguments(args):
    box, offered = toolbox_for_rejection()
    with pytest.raises(ToolboxArgumentError):
        asyncio.run(box.invoke(args, offered))


@pytest.mark.parametrize("args", [
    {"action": "call", "name": "bash"}, {"action": "call", "name": "load_skill"},
])
def test_mcp_does_not_forward_native_or_skill_tools(args):
    box, offered = toolbox_for_rejection()
    with pytest.raises(ToolboxCallError) as caught:
        asyncio.run(box.invoke(args, offered))
    assert caught.value.code == "tool_not_allowed"


def test_internal_tools_hidden_and_custom_names_preserved():
    from nexus_core.runtime import ToolDefinition
    for internal in INTERNAL:
        g = gateway(internal)
        assert g.visible == ({"read", "write", "edit", "skill"} if internal == "manage_skill" else set())
        assert g.target(call(internal)) is None
    assert "analyze_image" in INTERNAL and "save_checkpoint" in INTERNAL
    custom = ToolDefinition("write", "Custom write", {"type": "object", "properties": {}})
    instance = PublicGateway.__new__(PublicGateway)
    instance.originals = {"write": custom}
    instance.visible = {d.name for d in project_public(instance.originals)}
    assert instance.visible == {"write"}
    assert instance.target(call("write")).name == "write"
    # 仅有 list_files 时只开放 glob，不开放 grep/shell/read
    glob_only = gateway("list_files")
    assert glob_only.visible == {"glob"}
    assert glob_only.target(call("glob", path="/")).name == "list_files"
    assert glob_only.target(call("grep", query="x")) is None
    assert glob_only.target(call("shell", mode="run", command="ls")) is None
    # turn_tail 的 context_source 注入块不得盖过真实用户输入，也不得误触发场景工具
    g = gateway(*BUILTIN_TOOL_NAMES)
    async def offered():
        return g.originals.values()
    g._offered = offered
    history = [
        SimpleNamespace(role="user", content="请询问我选择方案"),
        SimpleNamespace(role="user", content="[Runtime reference: durable:note; not a new user request]\n记住文档", context_source="durable:note"),
    ]
    selected = {d.name for d in asyncio.run(g.select_turn((), {}, history))}
    assert "ask_user" in selected and "memory" not in selected and "knowledge" not in selected


def test_subagent_narrows_public_tool_names_without_widening():
    from nexus_worker.subagent import SubagentRunner
    runner = SubagentRunner.__new__(SubagentRunner)
    runner.parent_bindings = {
        "read_file": "v1", "search_files": "v1", "ask_user": "v1",
        "delegate_task": "v1", "save_checkpoint": "v1",
    }
    assert runner.tools_for(["read", "grep", "shell", "ask_user", "task"]) == {
        "read_file": "v1", "search_files": "v1",
    }


def test_skill_save_is_a_scoped_action():
    request = ToolCall(
        "save", "skill", '{"action":"save","name":"notes"}')
    for only in ("load_skill", "manage_skill", "save_skill"):
        assert gateway(only).target(request) is None
    g = gateway("manage_skill", "save_skill", "load_skill")
    assert g.target(request).name == "save_skill"
    assert g.target(ToolCall("save", "skill", '{"action":"save","name":"notes","version":2}')) is None
    assert g.target(call("save_skill")) is None


def test_tool_guidance_matches_granted_operations():
    """完整目录和部分授权均只说明可用动作，不能修改注册表。"""
    originals = {d.name: d for d in builtins().definitions()}
    before = json.dumps(originals["read_file"].parameters)
    tools = {d.name: d for d in project_public(originals)}
    assert set(tools) == set(ACTIONS)
    assert all(d.description.endswith(".") and "(" not in d.description for d in tools.values())
    assert all(field.get("description") for d in tools.values() for field in d.parameters["properties"].values())
    assert "Create requires" in tools["schedule"].parameters["properties"]["action"]["description"]
    assert "draft(path)" in tools["read"].parameters["properties"]["mode"]["description"]
    assert "save" in tools["skill"].description
    assert "visual question" in originals["analyze_image"].description
    subset = {d.name: d for d in project_public({k: originals[k] for k in ("read_file", "load_skill")})}
    assert "draft" not in json.dumps(subset["read"].parameters)
    assert "save" not in subset["skill"].description
    assert "load(name)" in subset["skill"].parameters["properties"]["action"]["description"]
    assert json.dumps(originals["read_file"].parameters) == before


def test_tool_guidance_reaches_chat_completions():
    """捕获 SDK 序列化后的请求体，确保用途及动作参数提示均可见。"""
    import httpx
    from nexus_core.runtime import ModelRequest
    from nexus_runtimes.native.models.openai_compatible import OpenAICompatibleModel

    def respond(request):
        tool = json.loads(request.content)["tools"][0]["function"]
        assert tool["description"] == "Read document sections."
        assert "read(document_id)" in tool["parameters"]["properties"]["action"]["description"]
        return httpx.Response(200, json={"choices": [{"index": 0, "finish_reason": "stop",
            "message": {"role": "assistant", "content": "ok"}}]})

    async def send():
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        model = OpenAICompatibleModel(model="test", api_key="test", http_client=client, options={"stream": False})
        try:
            request = ModelRequest((), project_public(gateway("read_document").originals), 128)
            return [chunk async for chunk in model.stream(request)]
        finally:
            await model.close()

    assert asyncio.run(send())

def test_skill_authoring_is_scoped_and_hides_management_fields():
    g = gateway("manage_skill", "load_skill")
    skill = next(d for d in project_public(g.originals) if d.name == "skill")
    props = skill.parameters["properties"]
    assert set(props) == {"name", "action", "description", "instructions"}
    assert props["action"]["enum"] == ["load", "create", "edit"]
    assert "create(name, description, instructions)" in props["action"]["description"]
    request = ToolCall("edit", "skill", '{"action":"edit","name":"notes"}')
    assert gateway("load_skill").target(request) is None
    assert json.loads(g.target(request).arguments) == {"action": "view", "name": "notes"}
    assert g.target(ToolCall("edit", "skill", '{"action":"edit","name":"notes","path":"x"}')) is None
    assert g.target(ToolCall("new", "skill", '{"action":"create","name":"notes"}')) is None

    async def offered():
        return [g.originals["load_skill"]]

    g._offered = offered
    asyncio.run(g.select_turn((), {}, []))
    assert g.target(request) is None


@pytest.mark.parametrize('strategy', ['dynamic', 'sticky', 'stable'])
def test_selection_never_retains_revoked_tools(strategy):
    g = gateway(*BUILTIN_TOOL_NAMES)
    g.selection_strategy = strategy
    live = dict(g.originals)

    async def offered():
        return live.values()

    g._offered = offered

    def select(text):
        return {d.name for d in asyncio.run(g.select_turn((), {}, [SimpleNamespace(role='user', content=text)]))}

    assert ('memory' in select('整理')) == (strategy == 'stable')
    assert 'memory' in select('记住')
    assert ('memory' in select('整理')) == (strategy != 'dynamic')
    for operation in ACTIONS['memory'].values():
        live.pop(operation)
    assert 'memory' not in select('记住')


def test_concurrent_users_share_exactly_one_system_version_across_spaces(tmp_path):
    """并发首次投影不应按用户复制共享技能或把其他 Run 的视图带入当前执行。"""
    from concurrent.futures import ThreadPoolExecutor
    from nexus_core.workspace import WorkspaceLayout
    from nexus_sandbox.skills import publish_view

    files = {"SKILL.md": "demo", "refs/readme.md": "details"}
    digest = content_hash("demo", {"refs/readme.md": "details"})

    def publish(index):
        layout = WorkspaceLayout(tmp_path, f"space-{index % 2}", f"user-{index}")
        view = tmp_path / "runtime/skill_views" / str(index)
        publish_view(layout, view, "system", "demo", digest, files, link=True)
        assert not layout.owner.exists()
        assert len(list(view.iterdir())) == 1
        return next(view.glob("*/refs/readme.md"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(publish, range(8)))
    cached, = (tmp_path / "runtime/skills").glob("*/refs/readme.md")
    assert all(path.samefile(cached) and path.read_text() == "details" for path in paths)
