"""精细回放的公司行动，现金、应收股息与持仓数量分别计量。"""

from collections import defaultdict
from datetime import date
from math import floor

from ..selection.store import Gap


def load_actions(db, symbols, start, end):
    """仅装载已实施的方案，出现多个候选时在持仓受影响时阻断。"""
    events = defaultdict(list)
    for row in db.execute(
        """SELECT symbol,ex_date,pay_date,cash_per_share,bonus_ratio,transfer_ratio,
      rights_ratio,split_factor,extra->>'stock_market_date' AS tradable FROM corporate_action
      WHERE symbol=ANY(%s) AND ex_date BETWEEN %s AND %s AND stage IN ('已除权除息','已实施')""",
        (symbols, start, end),
    ):
        events[(row["ex_date"], row["symbol"])].append(row)
    exits = {}
    for row in db.execute(
        """SELECT symbol,effective_date,exit_cash FROM symbol_change_history
      WHERE symbol=ANY(%s) AND effective_date BETWEEN %s AND %s AND exit_cash>=0 ORDER BY updated_at,id""",
        (symbols, start, end),
    ):
        exits[(row["effective_date"], row["symbol"])] = float(row["exit_cash"])
    return events, exits


class Entitlements:
    """登记持仓以除权日前收盘为准。应收款在派息日之前不得用于买入。"""

    def __init__(self, actions):
        self.events, self.exits = actions
        self.pending = defaultdict(float)
        self.log = []

    def settle(self, deal, positions, raw, fields):
        """开盘前处理公司行动。返回今日到账金额及需移除的退市证券。"""
        cash = 0.0
        expired = set()
        for symbol, pos in positions.items():
            key = (deal, symbol)
            if "listed" in raw and not raw["listed"].at[deal, symbol]:
                if key not in self.exits:
                    raise Gap(f"{deal} {symbol} 退市缺清算价格")
                paid = pos["qty"] * self.exits[key]
                cash += paid
                expired.add(symbol)
                self.log.append(
                    {
                        "day": str(deal),
                        "symbol": symbol,
                        "type": "退市清算",
                        "amount": paid,
                        "qty": -pos["qty"],
                        "pay": str(deal),
                    }
                )
                continue
            records = self.events.get(key, [])
            opening = fields["open"].at[deal, symbol]
            if not opening > 0:
                if records:
                    raise Gap(f"{deal} {symbol} 除权日缺开盘参考")
                continue
            ratio = opening / raw["open"].at[deal, symbol]
            if records:
                if len(records) != 1 or records[0]["rights_ratio"]:
                    raise Gap(f"{deal} {symbol} 重复方案或配股需另行核对")
                event = records[0]
                qty = pos["qty"]
                dividend = qty * float(event["cash_per_share"] or 0)
                factor = (
                    float(event["split_factor"] or 1)
                    + float(event["bonus_ratio"] or 0)
                    + float(event["transfer_ratio"] or 0)
                )
                delta = floor(qty * factor + 1e-8) - qty
                pay = event["pay_date"]
                if dividend:
                    if not pay or pay < deal:
                        raise Gap(f"{deal} {symbol} 缺有效派付日期")
                    self.pending[pay] += dividend
                    pos["cost"] -= dividend
                if delta and event["tradable"]:
                    pos["locked_until"] = date.fromisoformat(event["tradable"][:10])
                    pos["locked"] = delta
                pos["qty"] += delta
                self.log.append(
                    {
                        "day": str(deal),
                        "symbol": symbol,
                        "type": "分红送转",
                        "amount": dividend,
                        "qty": delta,
                        "pay": str(pay) if pay else "—",
                    }
                )
            elif abs(ratio / pos["ratio"] - 1) > 0.0001:
                raise Gap(f"{deal} {symbol} 参考价跳变，缺少已实施公司行动")
            pos["ratio"] = ratio
        for day in list(self.pending):
            if day <= deal:
                cash += self.pending.pop(day)
        return cash, expired
