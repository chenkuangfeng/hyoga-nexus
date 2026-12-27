"""十项 Parquet 事实数据。事务内按需装载，清单与任务、水位一起提交。"""

import os
import re
from contextlib import contextmanager
from datetime import date
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import duckdb
from psycopg import Connection, sql
from psycopg.pq import TransactionStatus

from .collection.tables import DATASET_TABLES

DATASETS = frozenset(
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
TABLES = {DATASET_TABLES[name] for name in DATASETS}
# 仅匹配内部 SQL 的关系位置，防止列名、统计标签、index_daily_bar 被误识别。
_RELATION = re.compile(
    r'\b(?:from|join|into|update|truncate)\s+"?(' + "|".join(TABLES) + r")\b",
    re.IGNORECASE,
)


def fields(table: str) -> tuple[str, str, str]:
    """日线和日频衍生数据按年，盘中数据按月。"""
    if table == "daily_bar":
        return "day", "fetched_at", "year"
    return (
        "business_date",
        "updated_at",
        "year" if table in {"technical_daily", "chip_daily"} else "month",
    )


@contextmanager
def engine():
    """每次操作独立的内存引擎，禁止隐式网络扩展。"""
    with duckdb.connect(
        config={
            "threads": 2,
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
        }
    ) as con:
        con.execute("SET TimeZone='UTC'")
        yield con


def restore(cur, root: Path, table: str, files: list[str]) -> int:
    """只读取清单中的不可变文件。通过 CSV COPY 保留 NULL、空串、JSON 与时区。"""
    if not files:
        return 0
    with TemporaryDirectory() as tmp, engine() as con:
        csv = Path(tmp) / "rows.csv"
        paths = [str(root / table / f"{key}.parquet") for key in files]
        con.read_parquet(paths, hive_partitioning=False).write_csv(
            str(csv), header=False
        )
        with (
            csv.open("rb") as stream,
            cur.copy(f'COPY "{table}" FROM STDIN (FORMAT csv)') as copy,
        ):
            while chunk := stream.read(1024 * 1024):
                copy.write(chunk)
        return cur.rowcount


def publish(
    cur, root: Path, table: str, symbol: str, period, previous: str | None
) -> None:
    """替换一个分区。旧版本不匹配时拒绝提交，避免并发补采相互覆盖。"""
    day, stamp, unit = fields(table)
    args = (table, symbol, period)
    if previous:
        cur.execute(
            """DELETE FROM parquet_file WHERE dataset=%s AND symbol=%s AND period=%s
                       AND file_id=%s""",
            (*args, previous),
        )
        if cur.rowcount != 1:
            raise RuntimeError("parquet_partition_changed")
    where = f"""symbol=%s AND {day}>=%s AND {day}<%s::date + interval '1 {unit}'"""
    params = (symbol, period, period)
    cur.execute(
        f'SELECT count(*) n,max({day}) latest,max({stamp}) modified FROM "{table}" WHERE {where}',
        params,
    )
    stats = cur.fetchone()
    if not stats["n"]:
        return
    directory = root / table
    directory.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    final = directory / f"{key}.parquet"
    with TemporaryDirectory(dir=directory) as tmp, engine() as con:
        csv = Path(tmp) / "rows.csv"
        part = Path(tmp) / "part.parquet"
        with (
            csv.open("wb") as stream,
            cur.copy(
                f'COPY (SELECT * FROM "{table}" WHERE {where} ORDER BY {day}) TO STDOUT (FORMAT csv, HEADER)',
                params,
            ) as copy,
        ):
            for block in copy:
                stream.write(block)
        cur.execute(
            """SELECT attname,typname FROM pg_attribute JOIN pg_type ON atttypid=pg_type.oid
                       WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum""",
            (table,),
        )
        # PostgreSQL numeric 没有精度上限，按原始十进制文本往返，避免 DOUBLE 舍入。
        types = {
            r["attname"]: {
                "int8": "BIGINT",
                "date": "DATE",
                "timestamptz": "TIMESTAMPTZ",
            }.get(r["typname"], "VARCHAR")
            for r in cur.fetchall()
        }
        con.read_csv(
            str(csv),
            header=True,
            columns=types,
            auto_detect=False,
            allow_quoted_nulls=False,
        ).write_parquet(str(part), compression="zstd")
        if con.read_parquet(str(part)).count("*").fetchone()[0] != stats["n"]:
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
    cur.execute(
        """INSERT INTO parquet_file(dataset,symbol,period,file_id,records,bytes,latest,modified,checksum)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *args,
            key,
            stats["n"],
            final.stat().st_size,
            stats["latest"],
            stats["modified"],
            checksum,
        ),
    )


class WarehouseConnection(Connection):
    """每个连接对应一个业务事务。临时关系复用现有约束、UPSERT 和跨表查询。"""

    warehouse: Path

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._versions = {}
        self._hydrated = {}
        self._loaded = {}
        self._root = None

    def _prepare(
        self, table: str, symbols: set[str] | None, dates: set[str] | None
    ) -> None:
        if table in self._loaded and self._loaded[table] is None:
            return
        with self.cursor() as cur:
            if self._root is None:
                cur.execute("SELECT to_regclass('parquet_store') AS store")
                if not cur.fetchone()["store"]:
                    return
                cur.execute(
                    "SELECT id,pg_advisory_xact_lock_shared(7020,'parquet_store'::regclass::int) FROM parquet_store"
                )
                self._root = self.warehouse / cur.fetchone()["id"]
                cur.execute("""CREATE TEMP TABLE changed_partition(
                    dataset text,symbol text,period date,PRIMARY KEY(dataset,symbol,period)) ON COMMIT DROP""")
            if table not in self._loaded:
                cur.execute(
                    f'CREATE TEMP TABLE "{table}" (LIKE "template_{table}" INCLUDING ALL) ON COMMIT DROP'
                )
                day, _, unit = fields(table)
                cur.execute(f"""CREATE TRIGGER track_changes AFTER INSERT OR UPDATE OR DELETE ON "{table}"
                    FOR EACH ROW EXECUTE FUNCTION parquet_changed('{day}','{unit}')""")
                self._loaded[table] = set()
            loaded = self._loaded[table]
            if symbols is not None and symbols <= loaded:
                return
            # 批量写入只需要包含待更新交易日的分区，后续跨期读取再补足其余文件。
            periods = None
            if dates:
                annual = fields(table)[2] == "year"
                periods = list(
                    {
                        date.fromisoformat(
                            str(d)[:7] + "-01" if not annual else str(d)[:4] + "-01-01"
                        )
                        for d in dates
                    }
                )
            cur.execute(
                """SELECT symbol,period,file_id,records FROM parquet_file WHERE dataset=%s
                           AND NOT(symbol=ANY(%s)) AND (%s::text[] IS NULL OR symbol=ANY(%s))
                           AND (%s::date[] IS NULL OR period=ANY(%s::date[]))""",
                (
                    table,
                    list(loaded),
                    list(symbols) if symbols else None,
                    list(symbols or []),
                    periods,
                    periods,
                ),
            )
            rows = [
                r
                for r in cur.fetchall()
                if (table, r["symbol"], r["period"]) not in self._versions
            ]
            if rows:
                cur.execute(f'ALTER TABLE "{table}" DISABLE TRIGGER track_changes')
                n = restore(cur, self._root, table, [r["file_id"] for r in rows])
                if n != sum(r["records"] for r in rows):
                    raise RuntimeError("parquet_row_count_mismatch")
                cur.execute(f'ALTER TABLE "{table}" ENABLE TRIGGER track_changes')
                self._hydrated[table] = self._hydrated.get(table, 0) + n
                for r in rows:
                    self._versions[table, r["symbol"], r["period"]] = r["file_id"]
            if periods is None:
                self._loaded[table] = None if symbols is None else loaded | symbols

    def execute(
        self,
        query,
        params=None,
        *,
        prepare=None,
        binary=False,
        symbols=None,
        dates=None,
    ):
        """未声明证券范围的关联查询装载完整关系，采集入口可明确限定本批证券。"""
        statement = (
            query.as_string(self) if isinstance(query, sql.Composable) else query
        )
        if isinstance(statement, str):
            for table in set(_RELATION.findall(statement)):
                self._prepare(table.lower(), symbols, dates)
        return super().execute(query, params, prepare=prepare, binary=binary)

    def commit(self) -> None:
        """先生成文件并切换清单，再提交事务；失败的文件不参与后续读取。"""
        try:
            if self._root and self.info.transaction_status == TransactionStatus.INTRANS:
                with self.cursor() as cur:
                    cur.execute(
                        "SELECT * FROM changed_partition ORDER BY dataset,symbol,period"
                    )
                    changes = cur.fetchall()
                    for r in changes:
                        key = (r["dataset"], r["symbol"], r["period"])
                        publish(cur, self._root, *key, self._versions.get(key))
                    # 事务表的 COPY 载入量从插入统计中扣除，只累计业务变更。
                    for table in sorted({r["dataset"] for r in changes}):
                        cur.execute(
                            """INSERT INTO parquet_stats(dataset,inserted,updated)
                            SELECT %s,n_tup_ins-%s,n_tup_upd FROM pg_stat_xact_user_tables
                            WHERE relid=%s::regclass ON CONFLICT(dataset) DO UPDATE SET
                            inserted=parquet_stats.inserted+excluded.inserted,
                            updated=parquet_stats.updated+excluded.updated""",
                            (table, self._hydrated.get(table, 0), table),
                        )
            super().commit()
        except Exception:
            self.rollback()
            raise
        self._reset()

    def rollback(self) -> None:
        """丢弃事务私有视图与旧分区版本。"""
        super().rollback()
        self._reset()

    def _reset(self):
        self._versions.clear()
        self._loaded.clear()
        self._hydrated.clear()
        self._root = None


def page(
    db: WarehouseConnection, table: str, scope: dict
) -> tuple[int, list[dict]] | None:
    """清单按授权证券、日期剪枝，DuckDB 只返回当前页。已装载时沿用事务内最新值。"""
    if table not in TABLES or table in db._loaded:
        return None
    import json

    row = db.execute(
        "SELECT id,pg_advisory_xact_lock_shared(7020,'parquet_store'::regclass::int) FROM parquet_store"
    ).fetchone()
    root = db.warehouse / row["id"] / table
    files = db.execute(
        """SELECT file_id FROM parquet_file WHERE dataset=%(table)s
        AND period<=%(hi)s AND latest>=%(lo)s
        AND (cardinality(%(symbols)s::text[])=0 OR symbol=ANY(%(symbols)s::text[]))
        AND (%(filter)s='' OR symbol=%(filter)s)""",
        {**scope, "table": table},
    )
    paths = [str(root / (r["file_id"] + ".parquet")) for r in files]
    if not paths:
        return 0, []
    day = fields(table)[0]
    daily = table == "daily_bar"
    market = "split_part(symbol,'.',1)" if daily else "market"
    where = f"FROM facts WHERE {market}=ANY(?) AND {day} BETWEEN ? AND ?"
    params = [scope["markets"], scope["lo"], scope["hi"]]
    if scope["subjects"]:
        where += " AND subject=ANY(?)"
        params.append(scope["subjects"])
    order = "symbol" if daily else "id DESC"
    with engine() as con:
        con.read_parquet(paths, hive_partitioning=False).create_view("facts")
        count = con.execute("SELECT count(*) " + where, params).fetchone()[0]
        result = con.execute(
            f"SELECT * {where} ORDER BY {day} DESC,{order} LIMIT 50 OFFSET ?",
            [*params, scope["offset"]],
        )
        names = [c[0] for c in result.description]
        rows = [dict(zip(names, values, strict=True)) for values in result.fetchall()]
    for r in rows:
        if daily:
            r.update(market=r["symbol"].split(".")[0], business_date=r["day"])
        else:
            r.update(extra=json.loads(r["extra"]), fetched_at=r["updated_at"])
    return count, rows


def vacuum(db: WarehouseConnection) -> int:
    """排他锁等待所有仓库读写结束，只删除本库无清单引用的历史文件。"""
    row = db.execute(
        "SELECT id,pg_advisory_xact_lock(7020,'parquet_store'::regclass::int) FROM parquet_store"
    ).fetchone()
    root = db.warehouse / row["id"]
    live = {r["file_id"] for r in db.execute("SELECT file_id FROM parquet_file")}
    removed = 0
    for table in TABLES:
        for path in (root / table).glob("*.parquet"):
            if re.fullmatch("[a-f0-9]{32}", path.stem) and path.stem not in live:
                path.unlink()
                removed += 1
    return removed
