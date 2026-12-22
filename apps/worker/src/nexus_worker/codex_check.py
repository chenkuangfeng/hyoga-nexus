"""Worker 本机 Codex 自检。仅进行独立 stdio 握手，不创建线程、不调用模型或工具。"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import tempfile
from uuid import UUID

from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from nexus_core.runtime import RuntimeFault
from nexus_core.runtime.failures import safe_failure_details
from nexus_platform.configuration import CodexSettings, DatabaseConfigurationError, codex_settings, resolve_database_url
from nexus_platform.persistence.models import ModelProfileRecord, RunEventRecord, RunRecord
from nexus_runtimes.adapters.codex import (
    AsyncCodexAppServerClient, CodexAppServerError, CodexTransportClosedError, codex_sandbox_read_paths,
    probe_codex_cli_sync,
)

from .codex import profile_provider_args, sandbox_args, workspace_permissions


def inspect_run(db: Session, run_id: UUID, settings: CodexSettings) -> dict:
    """仅对本机有数据库访问权限的运维人员展示固定字段。模型配置为查询时的值。"""
    run = db.execute(select(
        RunRecord.tenant_id, RunRecord.config_snapshot['runtime_type'].as_string(),
        RunRecord.config_snapshot['model_profile_id'].as_string(), RunRecord.error_details,
    ).where(RunRecord.id == run_id)).one_or_none()
    if not run or run[1] != 'codex':
        return {'error': 'codex_run_not_found'}
    result = {
        'recorded': safe_failure_details(run.error_details),
        'model_started': bool(db.scalar(select(RunEventRecord.id).where(
            RunEventRecord.run_id == run_id, RunEventRecord.event_type == 'model.started',
        ).limit(1))),
    }
    model = db.execute(select(
        ModelProfileRecord.options['protocol'].as_string(),
        func.length(func.trim(ModelProfileRecord.options['base_url'].as_string())) > 0,
        ModelProfileRecord.credential_reference_id.is_not(None),
    ).where(ModelProfileRecord.id == UUID(run[2]), ModelProfileRecord.tenant_id == run.tenant_id)).one_or_none()
    if not model:
        return {**result, 'error': 'model_not_found'}
    protocol, has_url, credential = model
    profile_auth = settings.auth_mode == 'model_profile'
    result['current_protocol'] = protocol if protocol in (
        'openai_responses', 'openai_chat_completions', 'anthropic_messages'
    ) else 'unspecified' if not protocol else 'unknown'
    result['uses_custom_provider'] = bool(profile_auth and has_url)
    result['uses_bridge'] = profile_auth and protocol in ('openai_chat_completions', 'anthropic_messages')
    if result['uses_custom_provider'] and not result['uses_bridge']:
        try:
            profile_provider_args('http://127.0.0.1:1/v1', protocol)
        except RuntimeFault as exc:
            result['error'] = exc.code
    return result


async def check_handshake(settings: CodexSettings) -> dict:
    """以隔离的模拟 Responses 配置验证本机命令解析、路径转义、配置键和初始化。"""
    probe = await asyncio.to_thread(probe_codex_cli_sync, settings.codex_bin)
    if not probe.version_supported or probe.version is None:
        return {'error': probe.reason or 'version_probe_failed'}
    result = {
        'version': '.'.join(map(str, probe.version)),
        'declared': {'isolated_skills': settings.isolated_skills,
                     'steer': settings.steer},
        'features': {name: enabled for name, enabled in settings.feature_flags},
    }
    if settings.enabled:
        from nexus_runtimes.adapters.codex.prompt import tool_guidelines

        try:
            tool_guidelines()
        except RuntimeFault as exc:
            return {**result, 'error': exc.details.get('reason', exc.code)}
    with tempfile.TemporaryDirectory(prefix='nexus codex check ') as root:
        home, work, outputs = (Path(root) / name for name in ('home', 'work', 'outputs'))
        for path in (home, work, outputs):
            path.mkdir(mode=0o700)
        args = sandbox_args(False, settings.network_access, outputs)
        args.extend(workspace_permissions(work, outputs, home, read_only=False, network=settings.network_access,
                                          cli_paths=codex_sandbox_read_paths(settings.codex_bin)))
        args.extend(profile_provider_args('http://127.0.0.1:1/v1', 'openai_responses'))
        for name, enabled in settings.feature_flags:
            args.extend(['-c', f'features.{name}={"true" if enabled else "false"}'])
        if settings.strict_isolation:
            for key in ('features.multi_agent=false', 'features.goals=false', 'web_search="disabled"'):
                args.extend(['-c', key])
        if settings.enabled:
            for key in ('include_permissions_instructions=false', 'include_environment_context=false',
                        'include_collaboration_mode_instructions=false', 'project_doc_max_bytes=0'):
                args.extend(['-c', key])
        client = AsyncCodexAppServerClient(
            codex_bin=settings.codex_bin, codex_home=str(home), cwd=str(work), extra_args=args,
            extra_env={'NEXUS_CODEX_API_KEY': 'local-probe-only'},
        )
        try:
            await client.start()
            await client.initialize(timeout=settings.startup_timeout_seconds)
            return {**result, 'initialize': 'ok'}
        except CodexTransportClosedError:
            return {**result, 'error': 'transport_closed', **await client.transport_diagnostics()}
        except TimeoutError:
            return {**result, 'error': 'initialize_timeout'}
        except CodexAppServerError:
            return {**result, 'error': 'initialize_rejected'}
        finally:
            await client.close()


def main() -> int:
    """打印可分享的 JSON。非零退出表示部署、握手或 Run 配置检查失败。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', type=UUID, help='可选，检查此 Codex Run 绑定的模型当前协议')
    args = parser.parse_args()
    try:
        settings = codex_settings()
    except DatabaseConfigurationError:
        print('{"error":"invalid_codex_settings"}')
        return 1
    if not settings.enabled:
        print('{"error":"codex_disabled"}')
        return 1
    try:
        handshake = asyncio.run(check_handshake(settings))
    except OSError:
        handshake = {'error': 'check_cli_and_directory_permissions'}
    result = {'auth_mode': settings.auth_mode, 'probe': handshake}
    if args.run_id:
        # 避免启动 Worker、领取队列或变更数据库。禁止将 SQL、连接信息写入诊断。
        try:
            engine = create_engine(resolve_database_url())
            try:
                with Session(engine) as db:
                    result['run'] = inspect_run(db, args.run_id, settings)
            finally:
                engine.dispose()
        except (SQLAlchemyError, DatabaseConfigurationError, ValueError, TypeError, OSError):
            result['run'] = {'error': 'run_lookup_failed'}
    print(json.dumps(result, ensure_ascii=True))
    return int('error' in handshake or 'error' in result.get('run', {}))


if __name__ == '__main__':
    raise SystemExit(main())
