"""统一板块身份和逐股完整名单。调用方负责与进度、任务检查点一起提交。"""


def _board(db, source, kind, name, level, parent, code, quote, day, job, listed=False):
    """同一来源先按代码匹配。仅无歧义时将无代码的行业挂到目录。"""
    if not name or not name.strip():
        raise ValueError("incomplete")
    rows = db.execute(
        """
        SELECT b.id,b.name,b.parent_id,b.status,s.source_code,s.quote_code
        FROM board_master b JOIN board_source_mapping s ON s.board_id=b.id
        WHERE b.taxonomy=%s AND s.provider=%s AND b.board_type=%s AND b.level=%s
        AND (s.source_code=%s OR (b.name=%s AND (%s::text IS NULL OR s.source_code IS NULL)
            AND (%s::bigint IS NULL OR b.parent_id IS NULL OR b.parent_id=%s)))
        ORDER BY s.source_code NULLS LAST""",
        (source, source, kind, level, code, name, code, parent, parent),
    ).fetchall()
    if len(rows) > 1:
        raise ValueError("identity")
    if rows:
        old = rows[0]
        key = old["id"]
        if code and not listed and old["status"] == "listed":
            name = old["name"]
        parent = parent or old["parent_id"]
        code = code or old["source_code"]
        quote = quote or old["quote_code"]
        status = "listed" if listed else old["status"]
        if (name, parent, code, quote, status) == tuple(
            old[f] for f in ("name", "parent_id", "source_code", "quote_code", "status")
        ):
            return key, 0, 0
        db.execute(
            """UPDATE board_master SET name=%s,parent_id=%s,status=%s,updated_at=clock_timestamp()
            WHERE id=%s""",
            (name, parent, status, key),
        )
    else:
        key = db.execute(
            """INSERT INTO board_master(board_type,name,taxonomy,level,parent_id,status)
            VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
            (kind, name, source, level, parent, "listed" if listed else "pending"),
        ).fetchone()["id"]
    db.execute(
        """INSERT INTO board_source_mapping(board_id,provider,board_type,source_code,source_name,quote_code,job_id,business_date)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(board_id,provider) DO UPDATE SET
        source_code=excluded.source_code,source_name=excluded.source_name,quote_code=excluded.quote_code,
        job_id=excluded.job_id,business_date=excluded.business_date""",
        (key, source, kind, code, name, quote, job, day),
    )
    return key, int(not rows), int(bool(rows))


def _items(kind, r):
    """校验整条路径或概念清单，拒绝空集、重复代码及截断结果。"""
    if kind == "industry":
        path = [r["sector_l1"], r["sector_l2"]]
        if r.get("sector_l3"):
            path.append(r["sector_l3"])
        return [(i, n, None, None) for i, n in enumerate(path, 1)]
    items = r["_extra"].get("original", {}).get("概念映射", [])
    if (
        not items
        or len({i["code"] for i in items}) != len(items)
        or any(not i["code"] for i in items)
        or "，".join(i["name"] for i in items) != r["concepts"]
    ):
        raise ValueError("incomplete")
    return [(1, i["name"], i["code"], i.get("quote_code")) for i in items]


def save(db, job, dataset, source, rows, stats=None, changes=None):
    """仅对已验证的同来源、同类别、同股票做差集。退出历史保留每次原始加入时间。"""
    added = updated = 0
    # 目录和逐股请求可能同时首次发现同一板块。仅在写入阶段串行分配身份。
    db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("board:" + source,))
    for r in rows:
        if dataset == "板块目录":
            kind = r["board_type"]
            _, a, u = _board(
                db,
                source,
                kind,
                r["name"],
                2 if kind == "industry" else 1,
                None,
                r["board_code"],
                None,
                r["_d"],
                job,
                True,
            )
            added += a
            updated += u
            continue
        kind = "industry" if dataset == "行业成员" else "concept"
        symbol = r["_s"]
        if not symbol or symbol != r["security_id"]:
            raise ValueError("identity")
        keys = []
        parent = None
        for level, name, code, quote in _items(kind, r):
            key, _, _ = _board(
                db, source, kind, name, level, parent, code, quote, r["_d"], job
            )
            keys.append(key)
            if kind == "industry":
                parent = key
        removed = db.execute(
            """WITH gone AS (
            DELETE FROM board_membership m USING board_master b
            WHERE m.board_id=b.id AND m.provider=%s AND m.symbol=%s AND b.board_type=%s
            AND NOT (m.board_id=ANY(%s)) RETURNING m.*)
            INSERT INTO board_membership_history(board_id,symbol,provider,created_at,job_id,deleted_job_id)
            SELECT board_id,symbol,provider,created_at,job_id,%s FROM gone""",
            (source, symbol, kind, keys, job),
        ).rowcount
        inserted = db.execute(
            """INSERT INTO board_membership(board_id,symbol,provider,job_id)
            SELECT k,%s,%s,%s FROM unnest(%s::bigint[]) k
            WHERE NOT EXISTS (SELECT FROM board_membership m WHERE m.board_id=k
                AND m.symbol=%s AND m.provider=%s) ON CONFLICT DO NOTHING""",
            (symbol, source, job, keys, symbol, source),
        ).rowcount
        added += inserted
        updated += removed
        if changes is not None:
            changes[symbol] = changes.get(symbol, 0) + inserted + removed
    if dataset == "板块目录":
        # 目录只展示完整导航中仍存在的项目。移出目录不代表股票已退出。
        for kind in {r["board_type"] for r in rows}:
            codes = [r["board_code"] for r in rows if r["board_type"] == kind]
            updated += db.execute(
                """UPDATE board_master b SET status='inactive',updated_at=clock_timestamp()
                FROM board_source_mapping s WHERE s.board_id=b.id AND s.provider=%s AND b.board_type=%s
                AND b.status='listed' AND NOT(s.source_code=ANY(%s))""",
                (source, kind, codes),
            ).rowcount
    if stats is not None:
        stats.update(inserted=added, updated=updated)
    return added + updated
