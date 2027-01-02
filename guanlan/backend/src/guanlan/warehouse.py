"""十三项 Parquet 事实数据。事务内按需装载，清单与任务、水位一起提交。"""

import json
import os
import re
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import duckdb
from psycopg import Connection
from psycopg.pq import TransactionStatus

from . import day_coverage, stock_tracking
from .collection.tables import DATASET_TABLES, table_columns

INITIAL_DATASETS = frozenset(
    [
        "日线",
        "分钟",
        "港股分钟",
        "盘前分钟",
        "逐笔成交",
        "分时成交明细",
        "盘口档位",
        "集合竞价",
        "技术指标",
        "筹码分布",
    ]
)
DATASETS = INITIAL_DATASETS | {"估值", "交易状态"}
TABLES = {DATASET_TABLES[name] for name in DATASETS} | {"technical_score"}


def fields(table: str) -> tuple[str, str, str]:
    """日线和日频衍生数据按年，盘中数据按月。"""
    if table == "technical_score":
        return "day", "updated_at", "year"
    if table == "daily_bar":
        return "day", "fetched_at", "year"
    return (
        "business_date",
        "updated_at",
        "year"
        if table
        in {"technical_daily", "chip_daily", "security_status", "valuation_daily"}
        else "month",
    )


@contextmanager
def engine():
    """每个仓库事务使用独立内存引擎，禁止隐式网络扩展。"""
    with duckdb.connect(
        config={
            "threads": 2,
            "memory_limit": os.environ.get("GUANLAN_DUCKDB_MEMORY", "512MB"),
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
        }
    ) as con:
        con.execute("SET TimeZone='UTC'")
        yield con


# 与历史 Parquet 文件保持相同物理类型。不限精度的小数按十进制字符串往返。
DAILY = dict.fromkeys(
    [
        "symbol",
        "day",
        "fetched_at",
        "provider",
        "currency",
        "adjust",
        "opening",
        "high",
        "low",
        "closing",
        "job_id",
        "previous_close",
        "raw_volume",
        "volume_unit",
        "volume",
        "amount",
        "turnover",
        "change",
        "change_pct",
        "amplitude",
        "reference_price",
        "turnover_basis",
    ],
    "numeric",
)
DAILY.update(
    dict.fromkeys(
        ["symbol", "provider", "currency", "adjust", "volume_unit", "turnover_basis"],
        "text",
    )
)
DAILY.update(day="date", fetched_at="timestamptz", job_id="bigint")
COLUMNS = {
    DATASET_TABLES[name]: DAILY
    if name == "日线"
    else {
        "id": "bigint",
        "market": "text",
        "symbol": "text",
        "business_date": "date",
        "provider": "text",
        "identity_key": "text",
        "job_id": "bigint",
        "updated_at": "timestamptz",
        **dict(table_columns(name)),
        "extra": "jsonb",
    }
    for name in DATASETS
}
COLUMNS["technical_score"] = {
    "symbol": "text",
    "day": "date",
    "version": "text",
    "total": "double precision",
    "result": "jsonb",
    "updated_at": "timestamptz",
}
TYPES = {
    "double precision": "DOUBLE",
    "bigint": "BIGINT",
    "date": "DATE",
    "timestamptz": "TIMESTAMPTZ",
    "boolean": "BOOLEAN",
}


def _supplement(old: str, new: str) -> str:
    """保持原 jsonb 顶层合并语义，显式空值不删除键。"""
    return _value(json.loads(old) | json.loads(new), "jsonb")


def _value(value, kind):
    if value is None:
        return None
    if kind == "numeric":
        num = Decimal(str(value))
        if not num.is_finite():
            raise ValueError("non_finite_number")
        return format(num, "f")
    if kind == "jsonb":
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return value


class Rows(list):
    """已经取完的 DuckDB 结果，可在下一次查询后继续消费。"""

    def fetchone(self):
        return self[0] if self else None

    def fetchall(self):
        return list(self)


def _bind(statement, params):
    """内部查询共用的位置与命名占位符转为 DuckDB 参数，值永不插入 SQL。"""
    if isinstance(params, dict):
        args = []

        def replace(match):
            args.append(params[match[1]])
            return "?"

        return re.sub(r"%\((\w+)\)s", replace, statement), args
    return statement.replace("%s", "?"), params or []


def _period(table: str, day: str | date) -> date:
    day = date.fromisoformat(day) if isinstance(day, str) else day
    return day.replace(day=1, month=1 if fields(table)[2] == "year" else day.month)


def publish(
    db: "WarehouseConnection",
    table: str,
    symbol: str,
    period: date,
    previous: str | None,
) -> None:
    """DuckDB 直接写压缩分区，清单以旧文件 ID 做乐观并发检查。"""
    day, stamp, unit = fields(table)
    args = (table, symbol, period)
    if (
        previous
        and db.execute(
            """DELETE FROM parquet_file WHERE dataset=%s AND symbol=%s AND period=%s
                         AND file_id=%s""",
            (*args, previous),
        ).rowcount
        != 1
    ):
        raise RuntimeError("parquet_partition_changed")
    con = db._duck
    source = f"""FROM "work_{table}" WHERE symbol=? AND {day}>=? AND {day}<? + interval '1 {unit}'"""
    params = [symbol, period, period]
    coverage = "NULL"
    if table in day_coverage.FILTERS:
        column, condition = day_coverage.FILTERS[table]
        coverage = f"list({column}) FILTER (WHERE {condition})"
    count, latest, modified, days = con.execute(
        f"SELECT count(*),max({day}),max({stamp}),{coverage} " + source, params
    ).fetchone()
    if not count:
        return
    data = con.sql(f"SELECT * {source} ORDER BY {day}", params=params)
    key, size, checksum = write_file(con, db._root / table, data, count)
    db.execute(
        """INSERT INTO parquet_file(dataset,symbol,period,file_id,records,bytes,latest,modified,checksum,covered_days)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (*args, key, count, size, latest, modified, checksum,
         day_coverage.encode(period, days) if table in day_coverage.FILTERS else None),
    )


def write_file(con, directory, data, count):
    """压缩、复读校验并持久化文件和目录，返回清单元数据。"""
    directory.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    final = directory / f"{key}.parquet"
    with TemporaryDirectory(dir=directory) as tmp:
        part = Path(tmp) / "part.parquet"
        data.write_parquet(str(part), compression="zstd")
        if con.read_parquet(str(part)).count("*").fetchone()[0] != count:
            raise RuntimeError("parquet_row_count_mismatch")
        with part.open("rb+") as f:
            os.fsync(f.fileno())
            checksum = file_digest(f, "sha256").hexdigest()
        part.replace(final)
        if os.name == "posix":
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    return key, final.stat().st_size, checksum


def _recover_store(db: Connection, warehouse: Path) -> str:
    """清单为空时分配独立目录。有清单时只认唯一完整、校验一致的仓库。"""
    files = db.execute(
        "SELECT dataset,file_id,bytes,checksum FROM parquet_file"
    ).fetchall()
    if not files:
        return uuid4().hex
    candidates = []
    for root in warehouse.iterdir() if warehouse.is_dir() else ():
        if (
            not re.fullmatch("[a-f0-9]{32}", root.name)
            or root.is_symlink()
            or not root.is_dir()
        ):
            continue
        for row in files:
            if row["dataset"] not in TABLES:
                raise RuntimeError("unknown_parquet_dataset")
            path = root / row["dataset"] / (row["file_id"] + ".parquet")
            if (
                path.parent.is_symlink()
                or path.is_symlink()
                or not path.is_file()
                or path.stat().st_size != row["bytes"]
            ):
                break
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != row["checksum"]:
                    break
        else:
            candidates.append(root.name)
    if len(candidates) != 1:
        raise RuntimeError("parquet_store_unresolved")
    return candidates[0]


def _store_root(db: "WarehouseConnection", *, cleaning: bool = False) -> Path:
    """先锁再查，避免空表漏锁。清理不能创建标识或猜测文件所属目录。"""
    lock = "pg_advisory_xact_lock" if cleaning else "pg_advisory_xact_lock_shared"
    db.execute(f"SELECT {lock}(7020,'parquet_store'::regclass::int)")
    query = "SELECT id FROM parquet_store LIMIT 2"
    rows = db.execute(query).fetchall()
    if not rows and not cleaning:
        # READ COMMITTED 下等待前一个修复事务提交后重新取快照。
        # 固定快照无法看见并发插入，不能据此分配第二个仓库。
        if (
            db.execute("SHOW transaction_isolation").fetchone()["transaction_isolation"]
            != "read committed"
        ):
            raise RuntimeError("parquet_store_unresolved")
        db.execute("LOCK TABLE parquet_store IN SHARE ROW EXCLUSIVE MODE")
        rows = db.execute(query).fetchall()
        if not rows:
            key = _recover_store(db, db.warehouse)
            db.execute("INSERT INTO parquet_store(id) VALUES (%s)", (key,))
            return db.warehouse / key
    if len(rows) != 1:
        raise RuntimeError("parquet_store_unresolved")
    return db.warehouse / rows[0]["id"]


class WarehouseConnection(Connection):
    """普通 execute 只通 PostgreSQL。显式 facts 与 merge 使用事务私有 DuckDB。"""

    warehouse: Path

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._duck = None
        self._versions = {}
        self._dirty = set()
        self._counts = {}
        self._work = set()
        self._publication_guard = None
        self._stock_spans = []

    def _open(self) -> duckdb.DuckDBPyConnection:
        if self._duck is None:
            self._root = _store_root(self)
            self._context = engine()
            self._duck = self._context.__enter__()
            self._duck.create_function("supplement", _supplement)
            from .collection.indicators import register_indicators

            register_indicators(self._duck)
        return self._duck

    def _relation(
        self, table, symbols=None, periods=None, *, write=False, lo=None, hi=None
    ):
        """读路径只创建 DuckDB 视图。写路径只物化涉及的分区，后续读取合并事务内改动。"""
        columns = COLUMNS[table]
        con = self._open()
        if table not in self._work:
            ddl = ",".join(
                f'"{k}" {TYPES.get(t, "VARCHAR")}' for k, t in columns.items()
            )
            con.execute(f'CREATE TABLE "work_{table}" ({ddl})')
            self._work.add(table)
        where = ["dataset=%s"]
        args = [table]
        for name, values in (("symbol", symbols), ("period", periods)):
            if values is not None:
                where.append(f"{name}=ANY(%s)")
                args.append(list(values))
        if lo:
            where.append("latest>=%s")
            args.append(lo)
        if hi:
            where.append("period<=%s")
            args.append(hi)
        predicate = " AND ".join(where)
        files = self.execute(
            "SELECT symbol,period,file_id,records FROM parquet_file WHERE " + predicate,
            args,
        )
        pending = {}
        total = 0
        for r in files:
            key = (table, r["symbol"], r["period"])
            if key not in self._versions:
                pending[key] = r["file_id"]
                total += r["records"]
        if pending:
            paths = [
                str(self._root / table / f"{key}.parquet")
                for key in dict.fromkeys(pending.values())
            ]
            con.read_parquet(paths, hive_partitioning=False).create_view(
                "disk_rows", replace=True
            )
        if write:
            if pending:
                n = con.execute(
                    f'INSERT INTO "work_{table}" BY NAME SELECT * FROM disk_rows'
                ).fetchone()[0]
                if n != total:
                    raise RuntimeError("parquet_row_count_mismatch")
                self._versions.update(pending)
        else:
            union = " UNION ALL BY NAME SELECT * FROM disk_rows" if pending else ""
            query = f'SELECT * FROM "work_{table}"' + union
            if table == "security_status":
                # 事务内可能已经加载其他证券，查询仍限定请求的股票和年度。
                scope = {(s, p) for _, s, p in pending}
                scope.update(
                    (s, p)
                    for (t, s, p) in self._versions
                    if t == table
                    and (symbols is None or s in symbols)
                    and (hi is None or p <= hi)
                    and (lo is None or p.year >= lo.year)
                )
                con.execute(
                    """CREATE OR REPLACE TEMP TABLE status_scope AS
                    SELECT unnest(?::VARCHAR[]) symbol,unnest(?::DATE[]) AS period""",
                    [[s for s, _ in scope], [p for _, p in scope]],
                )
                query = f"""SELECT d.* FROM ({query}) d SEMI JOIN status_scope s
                    ON d.symbol=s.symbol AND date_trunc('year',d.business_date)=s.period"""
            con.execute(f'CREATE OR REPLACE VIEW "{table}" AS ' + query)
        return con

    def facts(
        self,
        table: str,
        statement: str,
        params=None,
        *,
        symbols=None,
        lo: date | None = None,
        hi: date | None = None,
    ):
        """单数据集白名单查询。跨存储关联在调用方按授权范围组合，返回字典行。"""
        if table not in TABLES:
            return self.execute(statement, params)
        con = self._relation(table, symbols, lo=lo, hi=hi)
        sql, values = _bind(statement, params)
        result = con.execute(sql, values)
        names = [col[0] for col in result.description]
        rows = Rows(dict(zip(names, r, strict=True)) for r in result.fetchall())
        for row in rows:
            for name, val in row.items():
                if isinstance(val, str):
                    kind = COLUMNS[table].get(name)
                    if kind == "numeric":
                        row[name] = Decimal(val)
                    elif kind == "jsonb":
                        row[name] = json.loads(val)
        return rows

    def stream_facts(self, table: str, statement: str, params, *, lo: date, hi: date):
        """按批读取文件中的原生列，供回测流式消费，调用者在事务内遍历。"""
        if table not in TABLES:
            raise ValueError("unknown_file_dataset")
        relation = self._relation(table, lo=lo, hi=hi).sql(statement, params=params)
        names = relation.columns
        while batch := relation.fetchmany(1024):
            for values in batch:
                yield dict(zip(names, values, strict=True))

    def _mark(self, table, rows):
        counts = self._counts.setdefault(table, [0, 0])
        for action, symbol, day in rows:
            key = (table, symbol, _period(table, day))
            self._versions.setdefault(key, None)
            self._dirty.add(key)
            if action != "DELETE":
                counts[action == "UPDATE"] += 1

    def pending_symbols(self, *tables: str) -> set[str]:
        """返回本事务尚未发布到文件清单的证券，供增量候选筛选使用。"""
        return {symbol for table, symbol, _ in self._dirty if table in tables}

    def remove(self, table: str, symbol: str, *, through: date | None = None) -> None:
        """删除单股截至指定日的记录，省略日期时删除全部。"""
        con = self._relation(table, {symbol}, write=True)
        day = fields(table)[0]
        rows = con.execute(
            f"""DELETE FROM "work_{table}" WHERE symbol=? AND {day}<=? RETURNING 'DELETE',symbol,{day}""",
            [symbol, through or date.max],
        ).fetchall()
        self._mark(table, rows)
        if rows and table in DATASET_TABLES.values():
            ds = next(k for k,v in DATASET_TABLES.items() if v == table)
            self.execute("DELETE FROM collection_cursor WHERE symbol=%s AND split_part(dataset,':',1)=%s", (symbol,ds))

    def merge(self, table: str, rows: list[dict], *, replace: bool = False, changes: dict | None = None, stats=None, track=True) -> int:
        """按日线或通用业务键合并批次。重复业务键取批内最后值，未改变的行不发布。changes 可按证券累计实写行数。"""
        if not rows:
            return 0
        cols = COLUMNS[table]
        day, stamp, _ = fields(table)
        daily = table == "daily_bar"
        keys = ("symbol", "day") if daily else ("market", "identity_key")
        score = table == "technical_score"
        if score:
            keys = ("symbol", "version", "day")
            replace = True
        unique = {tuple(r[k] for k in keys): r for r in rows}
        rows = [dict(r) for r in unique.values()]
        # 关系表移除后显式保留来源任务引用与日线约束。
        if score:
            versions = {r["version"] for r in rows}
            refs = self.execute(
                "SELECT version FROM score_rule WHERE version=ANY(%s) FOR KEY SHARE",
                (list(versions),),
            )
            if {r["version"] for r in refs} != versions:
                raise ValueError("unknown_score_rule")
        else:
            jobs = {r["job_id"] for r in rows}
            refs = self.execute(
                "SELECT id FROM job WHERE id=ANY(%s) FOR KEY SHARE", (list(jobs),)
            )
            if {r["id"] for r in refs} != jobs:
                raise ValueError("unknown_job")
        for r in rows:
            if score:
                if any(r.get(k) is None for k in (*keys, "result")) or (
                    r.get("total") is not None and not 0 <= r["total"] <= 100
                ):
                    raise ValueError("invalid_score")
                continue
            if any(r.get(k) is None for k in (*keys, day, "provider", "symbol")):
                raise ValueError("invalid_fact_key")
            if daily:
                low, opening, closing, high = (
                    Decimal(str(r[k])) for k in ("low", "opening", "closing", "high")
                )
                if not (
                    0 < low <= min(opening, closing) <= max(opening, closing) <= high
                    and r.get("currency")
                    and r.get("adjust")
                ):
                    raise ValueError("invalid_bar")
            else:
                r.setdefault("extra", {})
        con = self._relation(
            table,
            {r["symbol"] for r in rows},
            {_period(table, r[day]) for r in rows},
            write=True,
        )
        if not daily and not score:
            ids = self.execute(
                "SELECT nextval('parquet_record_id') AS id FROM generate_series(1,%s)",
                (len(rows),),
            )
            for r, ident in zip(rows, ids, strict=True):
                r["id"] = ident["id"]
        now = datetime.now(UTC)
        for r in rows:
            r.setdefault(stamp, now)
        arrays = []
        select = []
        for k, kind in cols.items():
            vals = [_value(r.get(k), kind) for r in rows]
            arrays.append(vals)
            select.append(f'unnest(?::{TYPES.get(kind, "VARCHAR")}[]) AS "{k}"')
        # 数值与单位、换手与分母必须成组覆盖，缺失的可选字段沿用已有值。
        updates = {}
        comparisons = []
        for k in cols:
            if k in (*keys, "id"):
                continue
            new, old = f'n."{k}"', f'o."{k}"'
            value = f"coalesce({new},{old})"
            if daily and k in ("volume", "volume_unit", "raw_volume"):
                value = f"CASE WHEN n.volume IS NOT NULL OR n.raw_volume IS NOT NULL THEN {new} ELSE {old} END"
            elif daily and k in ("turnover", "turnover_basis"):
                value = f"CASE WHEN n.turnover IS NOT NULL THEN {new} ELSE {old} END"
            elif k == "extra":
                value = new if replace else "supplement(o.extra,n.extra)"
            elif replace or k in (stamp, "job_id", "provider"):
                value = new
            # 跨来源不能把旧来源的可选字段归给新来源，避免形成虚假的完整记录。
            if not score and table in ("daily_bar", "valuation_daily", "security_status"):
                value = f"CASE WHEN n.provider IS DISTINCT FROM o.provider THEN {new} ELSE {value} END"
            updates[k] = value
            if k not in (stamp, "job_id", "provider") or (replace and k == "provider"):
                comparisons.append(f"({value}) IS DISTINCT FROM {old}")
        join = " AND ".join(f'o."{k}"=n."{k}"' for k in keys)
        assign = ",".join(f'"{k}"={v}' for k, v in updates.items())
        query = f"""MERGE INTO "work_{table}" o USING (SELECT {",".join(select)}) n ON {join}
            WHEN MATCHED AND ({" OR ".join(comparisons)}) THEN UPDATE SET {assign}
            WHEN NOT MATCHED THEN INSERT BY NAME
            RETURNING merge_action,symbol,{day}"""
        changed = con.execute(query, arrays).fetchall()
        if changes is not None:
            for _, symbol, _ in changed:
                changes[symbol] = changes.get(symbol, 0) + 1
        if stats is not None:
            stats["inserted"] = sum(action == "INSERT" for action, _, _ in changed)
            stats["updated"] = len(changed) - stats["inserted"]
        if daily and track:
            self.track_file_rows(
                "日线", rows[-1]["provider"],
                ((r["symbol"], r["day"]) for r in rows if r["adjust"] == "none"),
            )
        self._mark(table, changed)
        return len(changed)

    def track_file_rows(self, dataset, provider, rows):
        """先检测文件版本冲突，再在同一事务写跟踪表，避免提前锁住其他发布者。"""
        spans = {}
        for symbol, day in rows:
            lo, hi = spans.get(symbol, (day, day))
            spans[symbol] = min(lo, day), max(hi, day)
        self._stock_spans.append((dataset, provider, spans))

    def guard_publication(self, check) -> None:
        """在文件同步和清单更新后、事务提交前复核任务。检查抛错时回滚清单和业务写入。"""
        self._publication_guard = check

    def commit(self) -> None:
        """文件先于清单发布，冲突或写盘失败时回滚任务、水位及清单。"""
        try:
            if self.info.transaction_status == TransactionStatus.INTRANS:
                for key in sorted(self._dirty):
                    publish(self, *key, self._versions[key])
                for table, (ins, upd) in sorted(self._counts.items()):
                    self.execute(
                        "UPDATE parquet_stats SET inserted=inserted+%s,updated=updated+%s WHERE dataset=%s",
                        (ins, upd, table),
                    )
                for dataset, provider, spans in self._stock_spans:
                    stock_tracking.record(self, dataset, provider, (
                        (symbol, day) for symbol, pair in spans.items() for day in pair
                    ))
                if self._publication_guard is not None:
                    self._publication_guard(self)
            super().commit()
        except Exception:
            self.rollback()
            raise
        finally:
            self._reset()

    def rollback(self) -> None:
        """释放本次事务未发布的文件数据。"""
        try:
            super().rollback()
        finally:
            self._reset()

    def _reset(self):
        if self._duck is not None:
            self._context.__exit__(None, None, None)
            self._duck = None
        self._versions.clear()
        self._dirty.clear()
        self._counts.clear()
        self._work.clear()
        self._publication_guard = None
        self._stock_spans = []


def page(
    db: WarehouseConnection, table: str, scope: dict
) -> tuple[int, list[dict]] | None:
    """只扫描可见分区，按市场、对象和日期分页。"""
    if table not in TABLES:
        return None
    day = fields(table)[0]
    daily = table == "daily_bar"
    market = "split_part(symbol,'.',1)" if daily else "market"
    where = f'FROM "{table}" WHERE {market}=ANY(?) AND {day} BETWEEN ? AND ?'
    args = [scope["markets"], scope["lo"], scope["hi"]]
    symbols = scope["symbols"]
    if symbols:
        where += " AND symbol=ANY(?)"
        args.append(symbols)
    if scope["filter"]:
        where += " AND symbol=?"
        args.append(scope["filter"])
        symbols = [scope["filter"]]
    if scope["subjects"]:
        where += " AND subject=ANY(?)"
        args.append(scope["subjects"])
    order = "symbol" if daily else "id DESC"
    limits = {"symbols": symbols or None, "lo": scope["lo"], "hi": scope["hi"]}
    count = db.facts(table, "SELECT count(*) AS n " + where, args, **limits)[0]["n"]
    rows = db.facts(
        table,
        f"SELECT * {where} ORDER BY {day} DESC,{order} LIMIT 50 OFFSET ?",
        [*args, scope["offset"]],
        **limits,
    )
    for r in rows:
        if daily:
            r.update(market=r["symbol"].split(".")[0], business_date=r["day"])
        else:
            r.update(fetched_at=r["updated_at"])
    return count, rows


def vacuum(db: WarehouseConnection) -> int:
    """排他锁等待所有仓库读写结束，只删除本库无清单引用的历史文件。"""
    root = _store_root(db, cleaning=True)
    live = {r["file_id"] for r in db.execute("SELECT file_id FROM parquet_file")}
    removed = 0
    for table in TABLES:
        for path in (root / table).glob("*.parquet"):
            if re.fullmatch("[a-f0-9]{32}", path.stem) and path.stem not in live:
                path.unlink()
                removed += 1
    return removed
