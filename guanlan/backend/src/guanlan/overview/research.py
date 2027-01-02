"""个股研究使用已完成实验和历史截面，不触发训练或行情采集。"""

from bisect import bisect_left, bisect_right


def research(db, symbol, day):
    """按证券和截止日读取每日最新评分及最近 100 次选股、信号任务。"""
    scores = db.execute(
        """SELECT DISTINCT ON (day) day,detail->'scores' scores,detail->'raw' factors
    FROM composite_score WHERE symbol=%s AND version='v2' AND day<=%s
    ORDER BY day DESC,created_at DESC LIMIT 750""",
        (symbol, day),
    ).fetchall()
    experiments = db.execute(
        """WITH recent AS MATERIALIZED (
        SELECT id,result,request->'params'->>'kind' kind FROM quant_experiment
        WHERE state='done' AND request->'params'->>'kind' IN ('signal','pick')
        AND result->>'day'<=%s ORDER BY id DESC LIMIT 100)
        SELECT r.id,result->>'day' AS day,result->'contract'->>'horizon' horizon,
        result->'contract'->>'target' target,m.id AS version,
        CASE WHEN m.active THEN result->'values' END AS predictions,
        result->'picks' AS picks FROM recent r
        LEFT JOIN quant_model m ON m.id::text=r.result->>'version'
        WHERE result->'values' ? %s OR result->'picks' @> jsonb_build_array(jsonb_build_object('symbol',%s::text))
        ORDER BY day DESC,r.id DESC""",
        (str(day), symbol, symbol),
    ).fetchall()
    signals = []
    for row in experiments:
        predictions = row.pop("predictions")
        picks = row.pop("picks")
        if picks:
            for rank, p in enumerate(picks, 1):
                if p["symbol"] == symbol:
                    signals.append(dict(row, value=p["score"], rank=rank))
        elif predictions:
            value = predictions[symbol]["total"]
            pool = sorted(p["total"] for p in predictions.values())
            # 原始预测单位因目标不同，仅使用同一实验内的平均秩参与综合分。
            percentile = (
                (bisect_left(pool, value) + bisect_right(pool, value) - 1)
                * 50
                / (len(pool) - 1)
                if len(pool) > 1
                else None
            )
            signals.append(
                dict(row, value=value, percentile=percentile, size=len(pool))
            )
    comparison = (
        factor_ranks(db, symbol, scores[0]["day"], scores[0]["factors"])
        if scores
        else {}
    )
    return {"scores": scores, "signals": signals, **comparison}


def factor_ranks(db, symbol, day, factors):
    """以同日同市场已留存的个股原始值比较，至少 30 只，行业按当日成分。"""
    if not factors:
        return {}
    pool = db.execute(
        """WITH sector AS (
          SELECT subject FROM board_intervals
          WHERE board_type='industry' AND provider='ths' AND business_date<=%s AND (exit_date IS NULL OR exit_date>%s) AND lpad(record_id,6,'0')=%s
          ORDER BY subject LIMIT 1
        ), peers AS (
          SELECT lpad(record_id,6,'0') AS code FROM board_intervals
          WHERE board_type='industry' AND provider='ths' AND business_date<=%s AND (exit_date IS NULL OR exit_date>%s) AND subject IN (SELECT subject FROM sector)
        )
        SELECT DISTINCT ON (symbol) symbol,detail->'raw' AS factors,
          substring(symbol,4) IN (SELECT code FROM peers) AS peer,
          (SELECT subject FROM sector) AS industry
        FROM composite_score WHERE version='v2' AND day=%s AND symbol LIKE %s
        ORDER BY symbol,created_at DESC""",
        (day,day, symbol[3:], day,day, day, symbol[:3] + "%"),
    ).fetchall()

    def rank(k, v, peers):
        values = [
            r["factors"][k]
            for r in pool
            if (r["peer"] or not peers) and (r["factors"] or {}).get(k) is not None
        ]
        if len(values) < 30 or v is None:
            return None
        return (sum(x < v for x in values) + (values.count(v) - 1) / 2) / (
            len(values) - 1
        )

    return {
        "industry": pool[0]["industry"] if pool else None,
        "ranks": {k: [rank(k, v, False), rank(k, v, True)] for k, v in factors.items()},
    }


def price_scales(db, symbol, bars):
    """从最近日向前连续链接参考价，遇到缺口停止，不修改原始量额。"""
    from ..selection.engine import reference

    if len(bars) < 2:
        return []
    days = db.execute(
        """SELECT DISTINCT business_date FROM trade_calendar
      WHERE market=%s AND is_open AND business_date BETWEEN %s AND %s
      ORDER BY business_date DESC""",
        (symbol[:2], bars[-1]["day"], bars[0]["day"]),
    ).fetchall()
    scales = []
    for i, (day, bar) in enumerate(zip(days, bars, strict=False)):
        if (
            day["business_date"] != bar["day"]
            or not bar["closing"]
            or bar["closing"] <= 0
        ):
            break
        if not i:
            scales.append(1.0)
            continue
        base = reference(bars[i - 1])
        if not base:
            break
        scales.append(scales[-1] * base / bar["closing"])
    return scales if len(scales) > 1 else []
