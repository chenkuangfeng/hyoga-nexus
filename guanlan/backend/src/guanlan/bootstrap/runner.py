"""迁移完成后再补齐必需数据。检查使用只读快照，修复在同一事务中串行执行。"""

from dataclasses import dataclass
from pathlib import Path

from alembic.script import ScriptDirectory
from psycopg import Connection, Error, sql
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from ..config import Settings
from ..schedules import ScheduleError, validate_schedule
from ..selection.engine import Rules
from .defaults import Default, records


class BootstrapError(RuntimeError):
    """启动条件不满足，向运维人员提供不含数据库连接串和业务内容的提示。"""


@dataclass(frozen=True)
class Report:
    """检查时列出缺项，修复时仅列出本次实际新增项。"""

    version: str
    check: bool
    items: tuple[str, ...]

    def __str__(self) -> str:
        action = "缺失" if self.check else "补齐"
        detail = "、".join(self.items) or "无"
        return f"[Bootstrap] 数据库版本 {self.version}，{action} {len(self.items)} 项（{detail}）"


def _version(db: Connection) -> str:
    # 源码和镜像均从观澜部署目录读取迁移图，不对版本字符串作大小比较。
    # 镜像内包在 /app/.venv 下，源码包在 guanlan/backend/src 下。
    # Alembic 会导入迁移模块，不能误用当前工作目录中的其他项目。
    directory = next(
        (
            root / "migrations"
            for root in Path(__file__).resolve().parents
            if (root / "alembic.ini").is_file()
            and (root / "migrations/versions").is_dir()
        ),
        None,
    )
    if directory is None:
        raise BootstrapError("找不到随观澜部署的迁移目录，请核对安装路径")
    expected = sorted(ScriptDirectory(str(directory)).get_heads())
    actual = [
        row["version_num"]
        for row in db.execute(
            "SELECT version_num FROM alembic_version ORDER BY version_num"
        )
    ]
    if not expected or actual != expected:
        raise BootstrapError(
            f"数据库版本 {','.join(actual) or '未初始化'} 与应用 {','.join(expected)} 不一致，请核对连接和版本，按 README 执行 alembic upgrade head"
        )
    return ",".join(actual)


# 明确检查运行时依赖列，即使所有默认记录都已存在，也不能漏报表结构损坏。
_READ = {
    "collection_plan": """SELECT code,managed,enabled,schedule_type,config,next_run_at,
        last_run_at,extra_slot,revision,revisions FROM collection_plan""",
    "schedule_task": """SELECT code,name,description,kind,network,enabled,schedule_type,
        schedule_config,timezone,next_run_at,last_run_at,updated_at FROM schedule_task""",
    "collection_sources": "SELECT singleton,options FROM collection_sources",
    "collection_settings": "SELECT singleton,pick_days FROM collection_settings",
    "selection_settings": "SELECT singleton,spec,diagnostic,attempted_at FROM selection_settings",
}


def _validate(item: Default, row: dict) -> None:
    """仅核对必需结构和实际使用的时钟，保留自定义频率、授权、状态及版本。"""
    for field, value in item.values.items():
        if isinstance(value, dict) and not isinstance(row[field], dict):
            raise BootstrapError(f"{item.label}.{field} 应为 JSON 对象，请核对配置")
    if item.table == "collection_sources" and not isinstance(
        row["options"].get("disabled", []), list
    ):
        raise BootstrapError("collection_sources.disabled 应为列表，请核对配置")
    if item.table == "selection_settings":
        try:
            Rules.model_validate(row["spec"])
        except ValidationError:
            raise BootstrapError(
                "selection_settings.spec 不符合智能选股配置要求"
            ) from None
    if item.table == "schedule_task" and row["kind"] != "collection":
        raise BootstrapError(f"{item.label} 类型异常，请核对采集执行器")
    if item.table == "collection_plan" or (
        item.table == "schedule_task" and row["enabled"]
    ):
        try:
            validate_schedule(
                row["schedule_type"],
                row["config" if item.table == "collection_plan" else "schedule_config"],
            )
        except ScheduleError as exc:
            raise BootstrapError(f"{item.label} 调度时间无效，请核对配置") from exc


def _missing(db: Connection) -> list[Default]:
    existing = {}
    for table, query in _READ.items():
        # 没有主键时即使当前数据齐全也不能保证未来并发补齐的唯一性。
        primary = db.execute(
            """SELECT a.attname AS name FROM pg_index i
            JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=i.indkey[0]
            WHERE i.indrelid=%s::regclass AND i.indisprimary AND i.indisvalid
            AND i.indimmediate AND i.indnkeyatts=1""",
            (table,),
        ).fetchone()
        key = "code" if table in ("collection_plan", "schedule_task") else "singleton"
        if not primary or primary["name"] != key:
            raise BootstrapError(f"{table} 缺少必要主键 {key}，请核对数据库结构")
        for row in db.execute(query):
            existing[table, row[key]] = row
    missing = []
    for item in records():
        row = existing.get((item.table, item.key))
        if row is None:
            missing.append(item)
        else:
            _validate(item, row)
    return missing


def _insert(db: Connection, item: Default) -> bool:
    """标识符仅来自内置清单；并发保存优先，冲突时不覆盖用户修改。"""
    key = "singleton" if item.key is True else "code"
    fields = {key: item.key, **item.values}
    statement = sql.SQL(
        "INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) DO NOTHING"
    ).format(
        sql.Identifier(item.table),
        sql.SQL(",").join(map(sql.Identifier, fields)),
        sql.SQL(",").join(sql.Placeholder() for _ in fields),
        sql.Identifier(key),
    )
    return bool(
        db.execute(
            statement, [Jsonb(v) if isinstance(v, dict) else v for v in fields.values()]
        ).rowcount
    )


def bootstrap(cfg: Settings, *, check: bool = False) -> Report:
    """检查部署版本及默认数据，默认补缺。失败回滚并抛出 BootstrapError。"""
    try:
        with cfg.db() as db:
            if check:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            else:
                db.execute(
                    "SELECT pg_advisory_xact_lock(7323,hashtext('bootstrap:'||current_schema()))"
                )
            version = _version(db)
            missing = _missing(db)
            if check:
                return Report(version, True, tuple(i.label for i in missing))
            added = tuple(i.label for i in missing if _insert(db, i))
            if missing and _missing(db):
                raise BootstrapError("补齐后仍缺少必要记录，请检查数据库约束")
            return Report(version, False, added)
    except Error as exc:
        if exc.sqlstate in {"42P01", "42703", "42P10"}:
            raise BootstrapError(
                f"数据库缺少必要表、列或唯一约束（{exc.sqlstate}），请核对连接并检查 alembic upgrade head 迁移结果"
            ) from None
        raise BootstrapError(
            f"基础数据检查失败（{exc.sqlstate or '连接异常'}），请核对数据库连接、权限与约束"
        ) from None


def startup(cfg: Settings) -> None:
    """只在事务成功提交后输出启动结果。"""
    print(bootstrap(cfg), flush=True)
