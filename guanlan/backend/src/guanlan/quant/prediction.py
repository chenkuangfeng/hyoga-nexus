"""盘后只读已发布模型。预测只作旁路研究，失败必须保住原始规则名次。"""

import logging

import numpy as np
import pandas as pd

from ..selection.engine import Rules, adjusted, diversify
from ..selection.store import Gap, bars
from .factors import BASE
from .models import infer, project
from .training import features, read_model


def _inputs(db, days, pool):
    symbols = [r["symbol"] for r in pool]
    prices = bars(db, symbols, days)
    matrix = {k: {} for k in ("open", "high", "low", "close", "volume", "vwap")}
    for symbol in symbols:
        series = [prices[symbol][d] for d in days]
        values = adjusted(series)
        if not values:
            raise Gap("输入窗口不完整")
        for i, (bar, (c, h, o)) in enumerate(zip(series, values, strict=True)):
            scale = c / bar["closing"]
            for key, val in zip(
                matrix,
                (
                    o,
                    h,
                    bar["low"] * scale,
                    c,
                    bar["volume"],
                    bar["amount"] / bar["volume"] * scale,
                ),
                strict=True,
            ):
                matrix[key].setdefault(symbol, []).append(val)
    return project(features({k: pd.DataFrame(v) for k, v in matrix.items()})[-1])


def predict(db, days, report):
    """不允许事后发布的模型回填旧信号。整批评分失败则回退。"""
    if not report["pool"]:
        return None
    try:
        with db.transaction():
            version = db.execute(
                """SELECT * FROM quant_model WHERE active AND scope='market'"""
            ).fetchone()
            if not version:
                return None
            if version["through"] >= days[-1]:
                raise Gap("需等待训练截止日之后的交易日")
            import lightgbm as lgb

            model = read_model(version)
            if (
                model["features"] != list(BASE)
                or model["contract"] != "excess-5-v1"
                or model["rules"] != report["rules"]
            ):
                raise Gap("当前策略与通用模型训练配置不一致")
            x = _inputs(db, days, report["pool"])
            if not np.isfinite(x).all():
                raise Gap("部分候选特征缺失")
            scores = infer(lgb.Booster(model_str=model["model"]), x)
            if not np.isfinite(scores).all():
                raise Gap("通用预测覆盖不完整")
            values = {
                r["symbol"]: {"base": float(s), "total": float(s)}
                for r, s in zip(report["pool"], scores, strict=True)
            }
            from .personal import apply

            apply(db, version["id"], values, dict(zip(values, x, strict=True)))
            # 在副本上施加相同的风控和行业限制，分数相同时保留原始顺序。
            rules = Rules.model_validate(report["rules"])
            groups = {
                "rule": [r["symbol"] for r in report["pool"] if not r["excluded"]]
            }
            for key in ("base", "total"):
                ranked = sorted(
                    (dict(r) for r in report["pool"]),
                    key=lambda r: values[r["symbol"]][key],
                    reverse=True,
                )
                groups[key] = [
                    r["symbol"] for r in diversify(ranked, rules) if not r["excluded"]
                ]
            return {
                "groups": groups,
                "model": version["id"],
                "through": str(version["through"]),
                "values": values,
            }
    except Gap as exc:
        return {"error": str(exc)}
    except Exception:
        logging.getLogger(__name__).exception("旁路预测异常")
        return {"error": "模型不可用，保留规则清单"}
