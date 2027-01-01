"""本地任务互斥、恢复与产物原子提交。"""

import logging
from datetime import date, datetime

from psycopg.types.json import Jsonb

from ..market.windows import ZONE, cutoff
from ..selection.engine import Rules
from ..selection.store import Gap
from .configuration import Experiment, Learning
from .plans import schedule, schedule_signals


def calculate(db, req, rules, parent, request=None, progress=None):
    """历史任务与每日清单共享数据口径，独立保存结果。"""
    from ..backtesting.data import panel
    from .research import experiment, factor_report

    if req.kind == "personal":
        from .personal import fit_personal

        return fit_personal(db, parent, req.symbol)
    if req.kind == "factor" and req.factor.startswith("dragon."):
        from .event_panel import report

        return report(db, None, req, (request or {}).get("pool"))
    inputs = panel(db, req.end, rules, req.days)
    from .supplement import supplement

    if req.kind in ("factor", "diagnostic", "study", "monitor", "mine"):
        from .batch import base_pool
        from .configuration import Pool

        # 保留完整价格序列作预热，只在样本日限制截面与标签。
        pool = Pool(**request["pool"]) if request and request.get("pool") else req.pool
        if pool:
            inputs = (*inputs[:2], base_pool(db, inputs, pool))
    if req.kind in ("market", "signal", "diagnostic", "study", "monitor", "mine"):
        supplement(
            db,
            inputs,
            [
                *req.learning.features,
                "VAL.market_cap" if req.learning.transform == "市值中性" else None,
            ],
            preview=bool(
                req.kind == "diagnostic" and request and request.get("dataset")
            ),
        )
    if req.kind == "factor":
        supplement(
            db,
            inputs,
            [
                req.factor,
                req.peer,
                "VAL.market_cap" if req.preprocess == "市值中性" else None,
            ],
        )
    if req.kind in ("study", "monitor", "mine"):
        from .study import analyze

        return analyze(inputs, req)
    if req.kind == "diagnostic":
        from .diagnostics import diagnose

        return diagnose(
            inputs, req.learning, db, preview=bool(request and request.get("dataset"))
        )
    if req.kind in ("strategy", "pick", "search"):
        from .ranking import run

        return run(db, inputs, req)
    if req.kind == "market":
        if req.learning.batch:
            from .batch import train

            return train(db, inputs, req.learning, request, progress)
        from .training import market

        return market(db, inputs, rules, req.learning)
    if req.kind in ("signal", "portfolio"):
        from .signals import generate, simulate

        return (
            generate(db, inputs, req.version)
            if req.kind == "signal"
            else simulate(db, inputs, req.version, rules.limit, req)
        )
    if req.kind == "factor":
        if req.event_factor:
            from .event_panel import report

            return report(db, inputs, req)
        return factor_report(inputs, req.factor, req, db)
    return experiment(db, inputs, rules, req.kind == "optimize", req.cost)


def tick(cfg):
    """保持会话级互斥直至任务结束。重启优先恢复已领取且无持有者的任务。"""
    with cfg.db() as guard:
        if not guard.execute(
            "SELECT pg_try_advisory_lock(7042,'quant_experiment'::regclass::int) ok"
        ).fetchone()["ok"]:
            return False
        with cfg.db() as db:
            schedule(db, cutoff(datetime.now(ZONE)))
            schedule_signals(db, cutoff(datetime.now(ZONE)))
            from .recipes import schedule_picks

            schedule_picks(db, cutoff(datetime.now(ZONE)))
            row = db.execute("""UPDATE quant_experiment SET state='running' WHERE id=(
                SELECT id FROM quant_experiment WHERE state IN ('queued','running') ORDER BY id LIMIT 1 FOR UPDATE)
                RETURNING id,request""").fetchone()
        if not row:
            return False

        def progress(done, total, key):
            with cfg.db() as writer:
                if not writer.execute(
                    """UPDATE quant_experiment SET result=%s WHERE id=%s AND state='running' RETURNING id""",
                    (
                        Jsonb({"progress": {"done": done, "total": total, "key": key}}),
                        row["id"],
                    ),
                ).fetchone():
                    raise Gap("任务已取消")

        error = None
        result = None
        try:
            with cfg.db() as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                result = calculate(
                    db,
                    Experiment(**row["request"]["params"]),
                    Rules(**row["request"]["rules"]),
                    row["request"].get("parent"),
                    row["request"],
                    progress,
                )
        except Gap as exc:
            error = str(exc)
        except (ImportError, OSError):
            error = "缺少研究依赖或运行环境不可用，请检查 prediction 依赖和日志"
            logging.getLogger(__name__).exception("量化运行环境异常")
        except Exception:
            logging.getLogger(__name__).exception("量化任务失败 %s", row["id"])
            error = "研究失败，请按任务编号检查服务日志"
        if not guard.execute(
            "SELECT id FROM quant_experiment WHERE id=%s AND state='running' FOR UPDATE",
            (row["id"],),
        ).fetchone():
            return True
        # 模型、逐股记录和报告一起提交。写入失败回滚到保存点，避免坏任务反复阻塞队列。
        try:
            with guard.transaction():
                if isinstance(result, tuple):
                    from .training import install

                    result, artifact, history = result
                    params = row["request"]["params"]
                    install(
                        guard,
                        row["id"],
                        params.get("symbol") or Learning(**params["learning"]).scope,
                        date.fromisoformat(params["end"]),
                        artifact,
                        history,
                        row["request"].get("parent"),
                    )
                guard.execute(
                    """UPDATE quant_experiment SET state=%s,finished_at=clock_timestamp(),result=%s,error=%s
                    WHERE id=%s AND state='running'""",
                    ("error" if error else "done", Jsonb(result), error, row["id"]),
                )
        except Exception:
            logging.getLogger(__name__).exception("研究结果保存失败 %s", row["id"])
            guard.execute(
                """UPDATE quant_experiment SET state='error',finished_at=clock_timestamp(),
                error='研究结果保存失败，请检查服务日志' WHERE id=%s AND state='running'""",
                (row["id"],),
            )
    return True
