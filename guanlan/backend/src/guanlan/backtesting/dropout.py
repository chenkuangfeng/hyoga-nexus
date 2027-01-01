"""按 Qlib TopkDropoutStrategy 的 top/bottom 路径选股，使用本地 A 股次日开盘执行。"""

from ..selection.store import Gap
from .performance import summarize


def orders(held, scores, topk, n_drop):
    """在现有持仓和新增候选中淘汰末位，拒绝用较低分替换高分。"""

    def key(s):
        return (-scores.get(s, float("-inf")), s)

    today = sorted(scores.keys() - held, key=key)[: n_drop + topk - len(held)]
    combined = sorted(set(held).union(today), key=key)
    # 候选不足时仍在目标内的持仓不应被强制卖出；离开评分池的持仓可退出。
    outside = set(combined[topk:])
    sell = (
        {
            s
            for s in combined[-n_drop:]
            if s in held and (s in outside or s not in scores)
        }
        if n_drop
        else set()
    )
    return sorted(sell), today[: len(sell) + topk - len(held)]


def backtest(db, inputs, daily, request, topk, *, digest=None):
    """每日收盘观察，下一交易日开盘先卖后买。可比价格记账，原价判断涨跌停。"""
    fields, raw, _ = inputs
    days = list(fields["close"].index)
    first = days.index(min(daily))
    last = days.index(max(daily))
    if last + 1 >= len(days):
        raise Gap("缺少末次交易报价")
    symbols = sorted({symbol for scores in daily.values() for symbol in scores})
    if not set(symbols) <= set(fields["close"].columns):
        raise Gap("样本外证券与当前名录不一致")
    bounds = {
        (r["business_date"], r["symbol"]): r
        for r in db.facts(
            "security_status",
            """SELECT symbol,business_date,limit_up::double up,limit_down::double down
        FROM security_status WHERE symbol=ANY(?) AND business_date BETWEEN ? AND ? AND NOT suspended""",
            (symbols, days[first + 1], days[last + 1]),
            symbols=symbols,
            lo=days[first + 1],
            hi=days[last + 1],
        )
    }
    if digest is not None:
        for key in sorted(bounds):
            digest.update(str((key, bounds[key]["up"], bounds[key]["down"])).encode())
    # 网格共用同一组样本外分数与交易状态，避免重新训练或重复读取行情。
    pairs = [(topk, request.n_drop)] + [
        tuple(map(int, item.split("/"))) for item in request.grid
    ]
    comparisons = []
    primary = None
    for k, n in dict.fromkeys(pairs):
        result = _simulate(fields, raw, days, first, last, bounds, daily, request, k, n)
        if primary is None:
            primary = result
        comparisons.append(
            {
                "topk": k,
                "n_drop": n,
                **{key: result[key] for key in ("net", "drawdown", "sharpe", "fees")},
            }
        )
    return {**primary, "grid": comparisons}


def _simulate(fields, raw, days, first, last, bounds, daily, request, topk, n_drop):
    """组合目标经回撤门槛调整后执行，触发后只尝试退出剩余仓位。"""
    stopped = None
    holdings = {}
    cash = peak = request.account
    drawdown = fees = 0.0
    blocked = filled = 0
    curve = []
    trades = []
    for i in range(first, last + 1):
        day, deal = days[i], days[i + 1]
        sell, buy = (
            orders(holdings.keys(), daily[day], topk, n_drop)
            if day in daily
            else ([], [])
        )
        if stopped:
            sell, buy = sorted(holdings), []
        for symbol in sell:
            low = bounds.get((deal, symbol), {}).get("down")
            if not low or not raw["open"].at[deal, symbol] > low:
                blocked += 1
                continue
            amount = holdings.pop(symbol) * float(fields["open"].at[deal, symbol])
            fee = amount * request.close_cost / 10000
            fees += fee
            cash += amount - fee
            trades.append([str(deal), symbol, "卖出", amount, fee])
        buy = buy[: topk - len(holdings)]
        budget = cash / len(buy) if buy else 0
        for symbol in buy:
            up = bounds.get((deal, symbol), {}).get("up")
            if not up or not 0 < raw["open"].at[deal, symbol] < up or budget <= 0:
                blocked += 1
                continue
            amount = budget / (1 + request.cost / 10000)
            holdings[symbol] = amount / float(fields["open"].at[deal, symbol])
            cash -= budget
            fees += budget - amount
            filled += 1
            trades.append([str(deal), symbol, "买入", amount, budget - amount])
        value = cash
        for symbol, quantity in holdings.items():
            close = float(fields["close"].at[deal, symbol])
            if not close > 0:
                raise Gap(f"{deal} {symbol} 缺少持仓估值")
            value += quantity * close
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
        if request.stop and not stopped and drawdown * 100 >= request.stop:
            stopped = str(deal)
        curve.append(
            {
                "day": str(deal),
                "picked": len(holdings),
                "nav": value / request.account,
                "cash": cash,
            }
        )
    return {
        **summarize(curve),
        "stopped": stopped,
        "net": curve[-1]["nav"] - 1 if filled else None,
        "drawdown": drawdown if filled else None,
        "fees": fees,
        "blocked": blocked,
        "filled": filled,
        "curve": curve,
        "trades": trades,
    }
