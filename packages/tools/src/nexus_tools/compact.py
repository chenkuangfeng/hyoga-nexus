"""Native 模型工具投影。投影不注册新权限，所有操作仍由原网关执行。"""
import json
from dataclasses import replace

from nexus_core.native import BUILTIN_TOOL_NAMES
from nexus_core.runtime import ToolResult
from . import bridge
from .gateway import AuthorizedToolGateway

PRIMARY = {'write_file', 'edit_file', 'ask_user', 'run_skill', 'web_search', 'web_fetch',
           'analyze_image', 'delegate_task'}
SHELL = {'run': 'bash', 'start': 'job_start', 'wait': 'job_wait', 'cancel': 'job_cancel'}
GROUPS = {
    'skill': (('load_skill', 'read_skill_file', 'search_skills'),
              'Load by name, read by name and path, or search by query. Skills grant no permissions.'),
    'shell': (tuple(SHELL.values()), 'Run command or manage a background job. Use job_id for wait/cancel.'),
    'read_file': (('read_file', 'read_tool_output'), 'Read workspace path or stored tool output handle.'),
}


def _route(call):
    """仅改写选择器，业务参数留给原工具的严格校验。"""
    if call.name == 'exec_skill':
        return replace(call, name='run_skill')
    if call.name not in GROUPS:
        return call
    try:
        args = json.loads(call.arguments)
        if not isinstance(args, dict):
            return None
        if call.name == 'shell':
            name = SHELL[args.pop('action', 'run')]
            return replace(call, name=name, arguments=json.dumps(args, ensure_ascii=False))
        if call.name == 'skill':
            name = 'search_skills' if 'query' in args else 'read_skill_file' if 'path' in args else 'load_skill'
        else:
            name = 'read_tool_output' if 'handle' in args else 'read_file'
        return replace(call, name=name)
    except (KeyError, TypeError, ValueError, RecursionError):
        return None


def project(offered):
    """仅合并已通过权限过滤的参数，返回首轮定义和可搜索目录。"""
    remaining = {item.name: item for item in offered}
    result = []
    for alias, (names, description) in GROUPS.items():
        items = [remaining.pop(n) for n in names if n in remaining]
        if not items:
            continue
        props = {k: v for item in items for k, v in item.parameters['properties'].items()}
        required = set.intersection(*(set(d.parameters.get('required', [])) for d in items))
        if alias == 'shell':
            actions = [k for k, v in SHELL.items() if any(d.name == v for d in items)]
            props['action'] = {'type': 'string', 'enum': actions}
            if 'run' not in actions:
                required.add('action')
        result.append(replace(max(items, key=lambda d: (d.side_effects, d.requires_approval)),
            name=alias, description=description, parameters={'type': 'object', 'properties': props,
                'required': sorted(required), 'additionalProperties': False}))
    # 扩展注册表的非延迟工具保留原始协议，MCP 始终按需发现。
    custom = {n for n, d in remaining.items() if n not in BUILTIN_TOOL_NAMES and not bridge.is_deferrable(d)}
    for name in sorted((PRIMARY | custom) & remaining.keys()):
        result.append(remaining.pop(name))
    if 'manage_skill' in remaining:
        remaining['manage_skill'] = replace(remaining['manage_skill'], description=(
            'Create a private draft with skill_md and optional files. View before editing. '
            'Patch with old_string and new_string. Call save_skill after completing the draft.'))
    if remaining:
        search = bridge.bridge_definitions(remaining)[0]
        result.append(replace(search, description='Search tools. Matching tools appear next turn. '
                              + ', '.join(sorted(remaining))[:bridge.CATALOG_CHARS]))
    return tuple(sorted(result, key=lambda d: d.name)), remaining


class CompactGateway(AuthorizedToolGateway):
    """按 Run 固定授权候选。搜索结果只保存名称，恢复时重新从授权目录取定义。"""

    def __init__(self, *args, discovery_state=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.discovery_state = discovery_state if discovery_state is not None else {}

    def _search_results(self, names):
        selected = names[:bridge.MAX_RESULTS]
        self.discovery_state['discovered_tools'] = selected
        return selected

    async def definitions(self):
        offered = await self._offered()
        self.originals = {d.name: d for d in offered}
        base, self._catalog = project(offered)
        # 摘要覆盖未投影的原始参数，阻止恢复时静默替换同名工具。
        self.frozen_catalog = (*base, *sorted(offered, key=lambda d: d.name))
        return base

    def for_turn(self, base, state):
        """只加入最近一次搜索命中的有限个 schema。"""
        return (*base, *(self._catalog[n] for n in state.get('discovered_tools', []) if n in self._catalog))

    def may_suspend(self, call):
        target = _route(call)
        return bool(target and super().may_suspend(target))

    def scheduling_target(self, call):
        target = _route(call)
        if target and target.name in self.originals:
            return target, self.originals[target.name]
        return super().scheduling_target(call)

    async def execute(self, call, cancellation):
        target = _route(call)
        if target is None:
            return ToolResult('invalid_arguments', error_code='invalid_arguments')
        return await super().execute(target, cancellation)
