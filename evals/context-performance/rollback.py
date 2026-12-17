"""在临时库内以当前、迁移前、当前的顺序验证 Native 上下文交接。

运行 uv run --locked python evals/context-performance/rollback.py。
仅加载仓库中固定版本的旧 Runtime 源码，不切换 Git 分支，不访问已配置的数据库或模型。
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "411f4ef443108ecadf48739efba4f3d612e5bad1"


def exercise(directory: Path, phase: int) -> None:
    """每个阶段独立启动进程，校验实际加载的规划器及两个租户的模型输入。"""
    if phase == 1:
        sys.path.insert(0, str(directory / "packages/runtimes/src"))
    from nexus_runtimes.native.context.planning import plan_exchanges
    from nexus_platform.runs.summaries import append_summary, effective_handoff
    from nexus_platform.persistence.models import MessageRecord
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import sessionmaker
    from harness import (Base, CASES, Principal, RunRecord, ScriptedModel, Turn, build_registry,
                         create_run, open_session, run_once)

    expected = "nexus_runtimes.native.context.planning" if phase == 1 else "nexus_context.planning"
    assert plan_exchanges.__module__ == expected
    engine = create_engine(f"sqlite:///{directory / 'isolated.db'}")
    factory = sessionmaker(engine, expire_on_commit=False, autoflush=False)
    manifest = directory / "sessions.json"
    if phase == 0:
        Base.metadata.create_all(engine)
        sessions = [open_session(factory, CASES[0], {})[1:] for _ in range(2)]
        assert sessions[0][0] != sessions[1][0]
        manifest.write_text(json.dumps(sessions, default=str))
    principal = Principal("eval-owner", "eval")
    for index, (tenant, session) in enumerate(json.loads(manifest.read_text())):
        tenant_id, session_id = UUID(tenant), UUID(session)
        question = f"tenant-{index}-question-{phase}"
        with factory() as db:
            run, _ = create_run(db, principal, tenant_id, session_id, message=question,
                                idempotency_key=f"rollback-{phase}")
        model = ScriptedModel(Turn(answer=f"tenant-{index}-answer-{phase}"), [])
        run_once(factory, "eval", model_factory=lambda _: model, registry_factory=lambda _: build_registry(True))
        assert len(model.requests) == 1
        content = "\n".join(m.content for m in model.requests[0].messages)
        assert content.count(question) == 1 and f"tenant-{1-index}-" not in content
        if phase:
            assert content.count(f"tenant-{index}-handoff-{phase-1}") == 1
            assert f"tenant-{index}-question-{phase-1}" not in content
        with factory() as db, db.begin():
            assert db.get(RunRecord, run.id).status == "completed"
            count = db.scalar(select(func.count()).select_from(MessageRecord).where(
                MessageRecord.session_id == session_id))
            assert count == (phase + 1) * 2
            if phase < 2:
                previous = effective_handoff(db, session_id)
                row = append_summary(db, tenant_id=tenant_id, session_id=session_id, source_run_id=run.id,
                                     through_sequence=count, content=f"tenant-{index}-handoff-{phase}")
                assert row and row.supersedes_id == (previous.id if previous else None)
    engine.dispose()
    print(f"phase={phase} planner={expected} tenants=2")


def main() -> None:
    """从固定 Git 提交导出本地源码，阶段完成后自动清理临时数据库和代码。"""
    with TemporaryDirectory(prefix="nexus-rollback-") as temp:
        archive = Path(temp) / "baseline.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", str(archive), BASELINE,
                        "packages/runtimes/src"], cwd=ROOT, check=True)
        with ZipFile(archive) as source:
            source.extractall(temp)
        for phase in range(3):
            subprocess.run([sys.executable, str(Path(__file__).resolve()), temp, str(phase)],
                           cwd=temp, check=True)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    else:
        exercise(Path(sys.argv[1]), int(sys.argv[2]))
