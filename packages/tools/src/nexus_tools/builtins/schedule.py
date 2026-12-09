"""Scheduling tools (openspec 2026-12-09-automation-platform), group ``schedule``.

- ``schedule_list``: read-only list of caller's tasks.
- ``schedule_manage``: create, update, pause, resume or delete caller's tasks (requires approval).
  Models cannot grant ``auto_write`` or configure external webhook URLs through this tool.
- ``schedule_stop_current``: bound only inside an automation run that declares ``stop_condition``;
  stops the current automation permanently once its user-defined stop condition is satisfied.
"""
from __future__ import annotations

import json

from nexus_core.runtime import ToolDefinition, ToolResult
from nexus_tools.registry import RegisteredTool
from .services import store_of


def _service(context):
    return getattr(store_of(context), 'schedule', None)


def _stop_service(context):
    return getattr(store_of(context), 'schedule_stop', None)


def _failure(error) -> ToolResult:
    code = getattr(error, 'code', 'schedule_failed')
    detail = getattr(error, 'detail', '')
    return ToolResult(code + (f': {detail}' if detail else ''), error_code=code)


def schedule_stop_current_tool() -> RegisteredTool:
    """Internal tool injected into automation runs that carry a ``stop_condition``."""
    async def stop_current(arguments, context):
        stopper = _stop_service(context)
        if stopper is None:
            return ToolResult('schedule_stop_unavailable: no active stop condition on this run',
                              error_code='schedule_stop_unavailable')
        reason = str(arguments.get('reason') or '').strip()
        if not reason:
            return ToolResult('schedule_invalid: reason is required when stopping a schedule',
                              error_code='schedule_invalid')
        try:
            job = await stopper.stop(reason)
        except Exception as error:
            if getattr(error, 'code', None):
                return _failure(error)
            raise
        return ToolResult(json.dumps(job, ensure_ascii=False, indent=1))

    read = lambda r: r.data  # noqa: E731
    return RegisteredTool(
        ToolDefinition(
            'schedule_stop_current',
            'Stop the currently running scheduled task permanently because its user-defined stop_condition is now satisfied.',
            {
                'type': 'object',
                'properties': {
                    'reason': {
                        'type': 'string',
                        'minLength': 1,
                        'maxLength': 200,
                        'description': 'Short factual explanation of why the stop condition was met.',
                    },
                },
                'required': ['reason'],
                'additionalProperties': False,
            },
            side_effects=True,
            risk='probe',
            requires_approval=False,
        ),
        stop_current,
        read,
    )


def schedule_tools():
    """``schedule_list`` and ``schedule_manage``."""
    async def listing(arguments, context):
        service = _service(context)
        if service is None:
            return ToolResult('schedule_unavailable: scheduling is not available for this Run', error_code='schedule_unavailable')
        jobs = await service.list()
        return ToolResult(json.dumps(jobs, ensure_ascii=False, indent=1) if jobs else 'no scheduled tasks')

    async def manage(arguments, context):
        service = _service(context)
        if service is None:
            return ToolResult('schedule_unavailable: scheduling is not available for this Run', error_code='schedule_unavailable')
        action = arguments['action']
        try:
            if action == 'create':
                missing = [key for key in ('name', 'prompt', 'schedule') if not arguments.get(key)]
                if missing:
                    return ToolResult('schedule_invalid: create needs ' + ', '.join(missing), error_code='schedule_invalid')
                extra = {
                    key: arguments[key]
                    for key in ('session_mode', 'carry_last_result', 'max_runs', 'end_at', 'stop_condition', 'description')
                    if arguments.get(key) is not None
                }
                job = await service.create(
                    arguments['name'],
                    arguments['prompt'],
                    arguments['schedule'],
                    arguments.get('timezone') or 'UTC',
                    **extra,
                )
            elif action == 'update':
                if not arguments.get('id'):
                    return ToolResult('schedule_invalid: update needs the task id from schedule_list', error_code='schedule_invalid')
                patch = {
                    key: arguments[key]
                    for key in ('name', 'prompt', 'schedule', 'timezone', 'session_mode', 'carry_last_result',
                                'max_runs', 'end_at', 'stop_condition', 'description')
                    if key in arguments and arguments[key] is not None
                }
                job = await service.update(arguments['id'], **patch)
            else:
                if not arguments.get('id'):
                    return ToolResult('schedule_invalid: this action needs the task id from schedule_list', error_code='schedule_invalid')
                job = await service.change(arguments['id'], action)
        except Exception as error:
            if getattr(error, 'code', None):
                return _failure(error)
            raise
        return ToolResult(json.dumps(job, ensure_ascii=False, indent=1))

    read = lambda r: r.data  # noqa: E731
    yield RegisteredTool(ToolDefinition(
        'schedule_list',
        'List your scheduled tasks with their schedule, state, session mode and next run.',
        {'type': 'object', 'properties': {}, 'additionalProperties': False},
        read_only=True, idempotent=True, risk='read',
    ), listing, read)
    yield RegisteredTool(ToolDefinition(
        'schedule_manage',
        'Create, update, pause, resume or delete a scheduled task. A task runs the prompt as you, unattended, on this '
        'agent; it defaults to read_only mode (elevating to auto_write or configuring external webhooks must be done '
        'in the web UI). Supported schedules: {"kind":"interval","every_minutes":N>=5}, {"kind":"daily","at":"09:30"}, '
        '{"kind":"weekly","weekdays":[0,2,4],"at":"09:30"}, {"kind":"once","at":"2026-12-10T09:30:00"}, '
        '{"kind":"cron","expr":"0 9 * * 1-5"}.',
        {
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': ['create', 'update', 'pause', 'resume', 'delete']},
                'id': {'type': 'string', 'maxLength': 36},
                'name': {'type': 'string', 'maxLength': 120},
                'description': {'type': 'string', 'maxLength': 500},
                'prompt': {'type': 'string', 'maxLength': 4000, 'description': 'What to do each time; supports {{now}}, {{last_run_at}}, {{last_success_at}}, {{run_id}}, {{automation_name}}.'},
                'schedule': {'type': 'object'},
                'timezone': {'type': 'string', 'maxLength': 64, 'description': 'IANA name, for example Asia/Shanghai.'},
                'session_mode': {'type': 'string', 'enum': ['per_run', 'persistent']},
                'carry_last_result': {'type': 'boolean'},
                'max_runs': {'type': 'integer', 'minimum': 1},
                'end_at': {'type': 'string', 'maxLength': 64, 'description': 'Optional ISO 8601 end timestamp.'},
                'stop_condition': {'type': 'string', 'maxLength': 500, 'description': 'Optional natural-language stop rule.'},
            },
            'required': ['action'],
            'additionalProperties': False,
        },
        side_effects=True, risk='write', requires_approval=True,
    ), manage, read)
