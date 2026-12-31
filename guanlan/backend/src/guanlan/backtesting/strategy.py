"""日线策略组合回放。交易状态只在撮合时使用，组合决策只看前收盘。"""

import hashlib
import itertools
import math
from datetime import date
from statistics import fmean

import pandas as pd

from ..selection.store import Gap
from .actions import Entitlements, load_actions
from .performance import summarize
from .portfolio import number


def match(req, symbol, side, opening, bound, volume, budget, held, deal=None):
    """返回成交股数、模拟价格、费用和状态。容量用前日成交量估计。"""
    cfg = req.execution
    buy = side == "买入"
    fine = cfg.engine == "精细"
    if not opening > 0 or not bound:
        return 0, 0, 0, "停牌或缺报价边界"
    price = opening * (1 + cfg.slip / 10000 * (1 if buy else -1))
    if (buy and price >= bound) or (not buy and price <= bound):
        return 0, 0, 0, "触及价格限制"
    rate = req.cost if buy else req.close_cost
    if fine:
        tax = cfg.tax
        if cfg.historic_tax and deal:
            tax = 10 if deal < date(2023, 8, 28) else 5
        rate += cfg.transfer + (0 if buy else tax)
    quantity = (
        min(
            (budget / (1 + rate / 10000)) / price,
            (budget - cfg.minimum) / (1 + cfg.transfer / 10000) / price
            if fine
            else budget / price,
        )
        if buy
        else held
    )
    target = quantity
    if fine:
        if not volume > 0:
            return 0, price, 0, "缺前日成交量"
        quantity = min(quantity, math.floor(volume * cfg.capacity / 100))
        minimum, step = (
            (200, 1)
            if symbol.startswith("SH.688")
            else (100, 1 if symbol.startswith("BJ.") else 100)
        )
        if buy or quantity < held:
            quantity = math.floor(quantity / step) * step
            if quantity < minimum:
                return 0, price, 0, "资金或容量不足"
    if quantity <= 0:
        return 0, price, 0, "资金不足"
    amount = price * quantity
    fee = amount * rate / 10000
    if fine:
        commission = req.cost if buy else req.close_cost
        fee = (
            max(cfg.minimum, amount * commission / 10000)
            + amount * (rate - commission) / 10000
        )
        if buy and amount + fee > budget + 1e-6:
            return 0, price, 0, "费用超出预算"
    return (
        quantity,
        price,
        fee,
        "部分成交"
        if fine and target > math.floor(volume * cfg.capacity / 100)
        else "成交",
    )


def reason(spec, pos, price, age, rank, exit_signal):
    """退出优先于新买入，受阻或部分退出保留卖出意图。"""
    if pos.get("pending"):
        return pos["pending"]
    if exit_signal:
        return "卖出条件"
    if spec.loss and price <= pos["entry"] * (1 - spec.loss / 100):
        return "止损"
    if spec.trailing and price <= pos["peak"] * (1 - spec.trailing / 100):
        return "移动止损"
    if spec.profit and price >= pos["entry"] * (1 + spec.profit / 100):
        return "止盈"
    if spec.holding and age >= spec.holding:
        return "持有到期"
    if spec.rank_exit and rank > spec.rank_exit:
        return "排名退出"


def rebalance(dates, index, spec):
    """首日可入场，周和月按自然边界后的首个信号日重选。"""
    if not index:
        return True
    day, prev = dates[index], dates[index - 1]
    if spec.cadence == "每周":
        return day.isocalendar()[:2] != prev.isocalendar()[:2]
    if spec.cadence == "每月":
        return (day.year, day.month) != (prev.year, prev.month)
    return index % spec.interval == 0


def ordered_panel(scores, vol, limit):
    """快速模式在整个面板批量排序。参数搜索只缓存最近一组波动率上限的排序。"""
    if limit:
        scores = scores.where(vol * 100 <= limit)
    return scores.rank(axis=1, method="first", ascending=False, na_option="keep")


def replay(
    inputs,
    ranked,
    req,
    spec,
    dates,
    bounds,
    benchmark,
    details=True,
    ordered=None,
    actions=None,
):
    """逐日收盘形成目标，次日先卖后买。可比价格用于止损和跨日市值。"""
    f, raw, _ = inputs
    scores, exits, vol, breadth, sectors, _ = ranked
    cash = peak = value = req.account
    nav_base = 1.0
    rights = Entitlements(actions or ({}, {}))
    positions = {}
    blocked = filled = streak = 0
    stopped = None
    fees = turnover = 0.0
    curve = []
    orders = []
    snapshots = []
    trades = []
    profits = []
    for i, (day, deal) in enumerate(itertools.pairwise(dates)):
        if ordered is None:
            scores_day = scores.loc[day].dropna()
            if spec.volatility:
                scores_day = scores_day[
                    vol.loc[day, scores_day.index] * 100 <= spec.volatility
                ]
            rows = scores_day.sort_values(ascending=False, kind="stable")
            ranks = {s: n + 1 for n, s in enumerate(rows.index)}
        else:
            # 足够覆盖持仓和候选即可。退出排名从全截面读取。
            daily = ordered.loc[day]
            head = daily[daily <= 2 * spec.topk].sort_values()
            ranks = {s: int(v) for s, v in head.items()}
            for s in positions:
                if pd.notna(daily[s]):
                    ranks[s] = int(daily[s])
            rows = scores.loc[day, head.index]
        sell = {}
        for s, p in positions.items():
            why = reason(
                spec,
                p,
                p["mark"],
                i - p["i"] + 1,
                ranks.get(s, 99999),
                exits.at[day, s],
            )
            if stopped:
                why = "组合风控"
            if why:
                sell[s] = why
        buy = []
        if (
            not stopped
            and rebalance(dates, i, spec)
            and (not (spec.trend or spec.breadth) or breadth.at[day] >= spec.breadth)
        ):
            buy = [
                s
                for s in rows.index[: spec.topk + len(positions)]
                if s not in positions
            ][: spec.topk - len(positions) + len(sell)]
        weights = {s: 1.0 for s in buy}
        if spec.allocation == "波动率倒数":
            weights = {s: 1 / vol.at[day, s] if vol.at[day, s] > 0 else 0 for s in buy}
        if spec.allocation == "按评分" and buy:
            weights = {s: float(rows[s] - rows[buy[-1]] + 0.01) for s in buy}

        def sector(s, day=day):
            return sectors[day].get(s[3:], "未分类")

        if req.execution.engine == "精细":
            paid, expired = rights.settle(deal, positions, raw, f)
            cash += paid
            for symbol in expired:
                positions.pop(symbol)
                sell.pop(symbol, None)
        else:
            for s, p in positions.items():
                if "listed" in raw and not raw["listed"].at[deal, s]:
                    raise Gap(f"{deal} {s} 退市缺清算价格")
                adjusted = f["open"].at[deal, s]
                if adjusted > 0:
                    ratio = adjusted / raw["open"].at[deal, s]
                    p["qty"] = round(p["qty"] * ratio / p["ratio"], 8)
                    p["ratio"] = ratio
        for s in list(sell) + buy:
            buying = s in buy
            if buying and len(positions) >= spec.topk:
                break
            side = "买入" if buying else "卖出"
            if buying and s == buy[0]:
                available = cash
            budget = 0
            if buying:
                target = value / spec.topk
                if spec.allocation == "固定金额":
                    target = spec.fixed
                if spec.allocation in ("按评分", "波动率倒数"):
                    target = available * weights[s] / (sum(weights.values()) or 1)
                used = sum(
                    p["amount"] for t, p in positions.items() if sector(t) == sector(s)
                )
                budget = max(
                    0,
                    min(
                        target,
                        cash,
                        value * spec.cap / 100,
                        value * spec.sector_cap / 100 - used,
                    ),
                )
            boundary = bounds.get((deal, s), {}).get("up" if buying else "down")
            opening = raw["open"].at[deal, s] if f["open"].at[deal, s] > 0 else 0
            sellable = 0
            if not buying:
                position = positions[s]
                sellable = position["qty"]
                if position.get("locked_until", deal) > deal:
                    sellable -= position["locked"]
            qty, price, fee, status = match(
                req,
                s,
                side,
                opening,
                boundary,
                raw["volume"].at[day, s],
                budget,
                sellable,
                deal,
            )
            if not buying and sellable < positions[s]["qty"]:
                status = "部分成交" if qty else "送转股尚不可卖"
            amount = price * qty
            record = {
                "day": str(deal),
                "symbol": s,
                "side": side,
                "price": price,
                "qty": qty,
                "fee": fee,
                "status": status,
                "reason": sell.get(s, f"入选第 {ranks.get(s)} 名"),
            }
            if details:
                orders.append(record)
            if not buying:
                positions[s]["pending"] = sell[s]
            if not qty:
                blocked += 1
                continue
            turnover += amount
            fees += fee
            if details:
                trades.append([str(deal), s, side, amount, fee])
            if buying:
                filled += 1
                cash -= amount + fee
                ratio = f["open"].at[deal, s] / opening
                positions[s] = {
                    "qty": qty,
                    "entry": price * ratio,
                    "peak": price * ratio,
                    "ratio": ratio,
                    "i": i,
                    "amount": amount,
                    "cost": amount + fee,
                    "mark": price * ratio,
                }
            else:
                p = positions[s]
                fraction = qty / p["qty"]
                pnl = amount - fee - p["cost"] * fraction
                record.update(pnl=pnl, days=i - p["i"])
                profits.append(pnl)
                streak = streak + 1 if pnl < 0 else 0
                cash += amount - fee
                if fraction >= 1:
                    del positions[s]
                else:
                    p["qty"] -= qty
                    p["cost"] *= 1 - fraction
                    p["amount"] *= 1 - fraction
        receivable = sum(rights.pending.values())
        value = cash + receivable
        for s, p in positions.items():
            close = f["close"].at[deal, s]
            if close > 0:
                p["mark"] = close
            p["peak"] = max(p["peak"], p["mark"])
            p["amount"] = p["qty"] * p["mark"] / p["ratio"]
            value += p["amount"]
            if details:
                snapshots.append(
                    {
                        "day": str(deal),
                        "symbol": s,
                        "qty": p["qty"],
                        "amount": p["amount"],
                        "sector": sector(s),
                        "cost": p["cost"],
                        "stale": not close > 0,
                    }
                )
        peak = max(peak, value)
        if not stopped and (
            (spec.drawdown and 100 * (1 - value / peak) >= spec.drawdown)
            or (spec.streak and streak >= spec.streak)
        ):
            stopped = str(deal)
        nav_base *= 1 + benchmark.at[deal]
        curve.append(
            {
                "day": str(deal),
                "cash": cash,
                "receivable": receivable,
                "nav": value / req.account,
                "benchmark": nav_base,
                "picked": len(positions),
            }
        )
    metrics = summarize(curve)
    aligned = pd.Series([row["change"] for row in curve])
    base = benchmark.loc[dates[1:]].reset_index(drop=True)
    metrics["beta"] = (
        number(aligned.cov(base) / base.var())
        if len(base) > 1 and base.var() > 0
        else None
    )
    net = curve[-1]["nav"] - 1
    losses = [-p for p in profits if p < 0]
    wins = [p for p in profits if p > 0]
    streak_max = 0
    consecutive = 0
    for pnl in profits:
        consecutive = consecutive + 1 if pnl < 0 else 0
        streak_max = max(streak_max, consecutive)
    return {
        "streak": streak_max,
        "actions": rights.log,
        **metrics,
        "net": net,
        "annual": number((1 + net) ** (252 / len(curve)) - 1) if net > -1 else None,
        "excess": 1 + net - nav_base,
        "turnover": turnover / req.account,
        "win": len(wins) / len(profits) if profits else None,
        "payoff": fmean(wins) / fmean(losses) if wins and losses else None,
        "drawdown": -min(x["drawdown"] for x in curve),
        "fees": fees,
        "blocked": blocked,
        "filled": filled,
        "stopped": stopped,
        "curve": curve,
        "orders": orders,
        "positions": snapshots,
        "trades": trades,
        "grid": [],
    }


def simulate(db, inputs, ranked, req):
    """共用矩阵批量回放，开发段按净收益排序，留出段重新以现金开始。"""
    f, _, eligible = inputs
    cfg = req.execution
    scores = ranked[0]
    calendar = ranked[-1]
    first = calendar[calendar].first_valid_index()
    dates = [
        d
        for d in scores.index
        if first and d >= first and (not cfg.start or d >= cfg.start)
    ]
    if len(dates) < 2:
        raise Gap("没有可回放的信号区间，请检查条件、预热和样本外日期")
    if cfg.start and cfg.start < scores.index[0]:
        raise Gap("历史窗口未覆盖开始日")
    if any(w.field.startswith("#") for w in req.recipe.weights):
        last = calendar[calendar].last_valid_index()
        dates = dates[: dates.index(last) + 2] if last in dates else []
        if len(dates) < 2:
            raise Gap("没有匹配的样本外预测")
    symbols = list(scores.columns[scores.notna().any()])
    bounds = {
        (r["business_date"], r["symbol"]): r
        for r in db.facts(
            "security_status",
            """SELECT symbol,business_date,limit_up::double up,limit_down::double down FROM security_status
      WHERE symbol=ANY(?) AND business_date BETWEEN ? AND ? AND NOT suspended""",
            (symbols, dates[0], dates[-1]),
            symbols=symbols,
            lo=dates[0],
            hi=dates[-1],
        )
    }
    actions = (
        load_actions(db, symbols, dates[0], dates[-1]) if cfg.engine == "精细" else None
    )
    returns = f["close"].pct_change(fill_method=None)
    if cfg.benchmark == "同池等权":
        benchmark = returns.where(eligible.shift(fill_value=False)).mean(axis=1)
    elif cfg.benchmark in returns:
        benchmark = returns[cfg.benchmark]
    else:
        rows = db.execute(
            """SELECT business_date,close FROM index_daily_bar WHERE index_id=%s AND business_date BETWEEN %s AND %s AND return_type='price' ORDER BY updated_at,id""",
            (cfg.benchmark, scores.index[0], scores.index[-1]),
        )
        values = {
            r["business_date"]: float(r["close"])
            for r in rows
            if r["close"] and r["close"] > 0
        }
        if not values:
            raise Gap("所选基准没有本地数据")
        benchmark = pd.Series(values).reindex(scores.index).pct_change(fill_method=None)
    if benchmark.loc[dates[1:]].isna().any():
        raise Gap("基准收益缺失")
    from functools import lru_cache

    @lru_cache(maxsize=1)
    def ordering(limit):
        return ordered_panel(scores, ranked[2], limit) if cfg.engine == "快速" else None

    trials = []
    spec = req.recipe
    if cfg.search:
        cut = int((len(dates) - 1) * (100 - cfg.holdout) / 100)
        if min(cut, len(dates) - 1 - cut) < 5:
            raise Gap("开发和留出段分别至少需要五个交易日")
        for values in itertools.product(*cfg.search.values()):
            params = dict(zip(cfg.search, values, strict=True))
            candidate = type(spec)(**{**spec.model_dump(), **params})
            result = replay(
                inputs,
                ranked,
                req,
                candidate,
                dates[: cut + 1],
                bounds,
                benchmark,
                False,
                ordering(candidate.volatility),
                actions,
            )
            trials.append(
                {
                    "params": params,
                    "net": result["net"],
                    "filled": result["filled"],
                    "drawdown": result["drawdown"],
                    "sharpe": result["sharpe"],
                }
            )
        trials.sort(key=lambda row: (bool(row["filled"]), row["net"]), reverse=True)
        if not trials[0]["filled"]:
            raise Gap("开发段没有成交")
        spec = type(spec)(**{**spec.model_dump(), **trials[0]["params"]})
        dates = dates[cut:]
    metric = replay(
        inputs,
        ranked,
        req,
        spec,
        dates,
        bounds,
        benchmark,
        ordered=ordering(spec.volatility),
        actions=actions,
    )
    digest = hashlib.sha256()
    for frame in [*f.values(), eligible, scores, ranked[1], benchmark]:
        digest.update(pd.util.hash_pandas_object(frame).values.tobytes())
    digest.update(str(list(eligible.columns)).encode())
    if actions:
        for group in actions:
            for key in sorted(group):
                digest.update(str((key, group[key])).encode())
    for key in sorted(bounds):
        digest.update(str((key, bounds[key])).encode())
    for day in dates:
        digest.update(str((day, sorted(ranked[4][day].items()))).encode())
    # 个股图只保留持仓及成交附近的日线，按可比价格展示跨日走势。
    windows = {}
    for row in metric["positions"] + metric["orders"]:
        windows.setdefault(row["symbol"], set()).add(row["day"])
    bars = {}
    for symbol, active in windows.items():
        bars[symbol] = [
            [
                str(d),
                *[number(f[k].at[d, symbol]) for k in ("open", "high", "low", "close")],
            ]
            for d in dates
            if str(d) in active
        ]
    trend = (1 + benchmark).rolling(20).apply(math.prod, raw=True) - 1
    risk = benchmark.rolling(20).std()
    regimes = {}
    for d, row in zip(dates[1:], metric["curve"], strict=True):
        name = (
            "预热"
            if pd.isna(trend[d])
            else "上行"
            if trend[d] > 0.03
            else "下行"
            if trend[d] < -0.03
            else "震荡"
        )
        for label in [
            name,
            "高波动"
            if risk[d] > 0.015
            else "低波动"
            if pd.notna(risk[d])
            else "波动预热",
        ]:
            item = regimes.setdefault(label, {"days": 0, "net": 0})
            item["days"] += 1
            item["net"] = (1 + item["net"]) * (1 + row["change"]) - 1
    return {
        "bars": bars,
        "regimes": regimes,
        "metric": metric,
        "search": trials,
        "snapshot": digest.hexdigest(),
        "selected": spec.model_dump(),
    }
