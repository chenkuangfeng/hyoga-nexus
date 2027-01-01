"""交易状态共用年度文件。逐股清单仍是授权范围、统计和增量计算的依据。"""

from collections import defaultdict

MAX_SYMBOLS = 32
TABLE = "security_status"


def batches(dirty, versions):
    """被修改文件的其余证券必须一起重写，避免删除或修订后旧行继续可见。"""
    touched = {versions[key] for key in dirty if key[0] == TABLE and versions[key]}
    groups = defaultdict(list)
    for key, previous in versions.items():
        table, symbol, period = key
        if table == TABLE and (key in dirty or previous in touched):
            groups[symbol.split(".")[0], period].append(symbol)
    for (_, period), symbols in sorted(groups.items()):
        symbols.sort()
        for offset in range(0, len(symbols), MAX_SYMBOLS):
            yield period, symbols[offset : offset + MAX_SYMBOLS]


def publish_batch(db, period, symbols, write_file):
    """以旧清单版本为条件一次替换一组证券。单股清单分摊文件字节，总和等于物理大小。"""
    old = [
        (s, db._versions[TABLE, s, period])
        for s in symbols
        if db._versions[TABLE, s, period]
    ]
    if old:
        deleted = db.execute(
            """
            DELETE FROM parquet_file p USING unnest(%s::text[],%s::text[]) AS v(symbol,file_id)
            WHERE p.dataset='security_status' AND p.period=%s AND p.symbol=v.symbol AND p.file_id=v.file_id
        """,
            ([s for s, _ in old], [v for _, v in old], period),
        )
        if deleted.rowcount != len(old):
            raise RuntimeError("parquet_partition_changed")
    source = """FROM work_security_status WHERE symbol=ANY(?) AND business_date>=?
                AND business_date<? + interval '1 year'"""
    params = [symbols, period, period]
    con = db._duck
    stats = con.execute(
        "SELECT symbol,count(*),max(business_date),max(updated_at) "
        + source
        + " GROUP BY symbol ORDER BY symbol",
        params,
    ).fetchall()
    if not stats:
        return
    data = con.sql(
        "SELECT * " + source + " ORDER BY symbol,business_date", params=params
    )
    key, size, digest = write_file(
        con, db._root / TABLE, data, sum(r[1] for r in stats)
    )
    chunk, extra = divmod(size, len(stats))
    db.execute(
        """INSERT INTO parquet_file(dataset,symbol,period,file_id,records,bytes,latest,modified,checksum)
        SELECT 'security_status',symbol,%s,%s,records,bytes,latest,modified,%s
        FROM unnest(%s::text[],%s::bigint[],%s::bigint[],%s::date[],%s::timestamptz[])
        AS m(symbol,records,bytes,latest,modified)""",
        (
            period,
            key,
            digest,
            [r[0] for r in stats],
            [r[1] for r in stats],
            [chunk + int(i < extra) for i in range(len(stats))],
            [r[2] for r in stats],
            [r[3] for r in stats],
        ),
    )
