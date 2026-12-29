"""龙虎榜因子契约。按股票日计算；比例为小数，收益类指标为百分点。"""

from collections import Counter, defaultdict
from itertools import combinations, pairwise
from math import isfinite
from statistics import fmean, median, pstdev

from ..market.windows import ZONE
from ..review.metrics import stage

GROUPS = {
    "A": (
        "席位能力",
        "20日胜率 60日胜率 120日胜率 250日胜率 20日均益 60日均益 120日均益 250日均益 收益中位数 盈亏比 大跌率 收益波动 次日高开率 次日涨停率 T+2冲高率 连盈笔数 连亏笔数 胜率变化 均益变化 结算样本 同日超额收益 平滑胜率",
    ),
    "B": (
        "交易风格",
        "首板偏好 二板偏好 高位接力偏好 高度核心偏好 趋势偏好 反包偏好 弱转强偏好 低位偏好 高换手偏好 小盘偏好 大额成交偏好 题材集中 题材切换 重复参与率 双向交易率 三日再见卖榜率 同形态比例 风格漂移",
    ),
    "C": (
        "资金结构",
        "净买占比 榜买占比 榜卖占比 买卖比 买一占比 买三集中度 买方HHI 卖方HHI 买一卖一比 买卖不平衡 机构净额占比 机构买席数 机构卖席数 活跃席位净额占比 活跃买席数 高胜率买额占比 双向金额占比 净额流通值比 买额历史分位 净买变化率",
    ),
    "D": (
        "卖方抛压",
        "卖席买入胜率 卖出后下跌率 卖一成交占比 活跃卖额占比 机构净卖强度 前买转卖率 前核心卖出强度 活跃同卖数 连续净卖天数 买卖能力差 卖额历史分位 历史承接均益",
    ),
    "E": (
        "组合关系",
        "共同买入次数 组合胜率 组合均益 Jaccard 提升度 条件共买率 机构游资同买 机构游资分歧 组合收益增量 买卖反向率",
    ),
    "F": (
        "市场情绪",
        "上涨比例 涨停数 跌停数 炸板率 最高连板 首板晋级率 二板晋级率 高位晋级率 昨涨停溢价 昨连板收益 昨上榜收益 近期席位均益 高位大跌率 市场成交变化 情绪分 情绪阶段",
    ),
    "G": (
        "题材板块",
        "题材涨停数 题材热度占比 题材连续日 题材涨停变化 题材最高板 题材高度差 题材成交份额 题材换手均值 题材资金净额比 题材活跃买席 同情绪席位超额 同题材席位均益",
    ),
    "H": (
        "技术形态",
        "涨幅 换手 五日动量 十日动量 二十日动量 五日乖离 二十日乖离 RSI14 ATR14比 振幅 量比 二十日位置 上影占比 首封分钟 炸板次数 连板数",
    ),
    "I": (
        "筹码资金",
        "获利比例 成本偏离 集中度 成本区间宽度 主力净占比 超大单占比 大单占比 中单占比 小单占比 价资背离",
    ),
    "J": ("股本财务", "流通市值 总市值 ROE 盈利增速 营收增速 毛利率 PE PB"),
    "K": ("公告风险", "减持公告 解禁公告 监管公告 业绩预告 诉讼立案 风险警示"),
}
CATALOG = [
    {"id": f"{g}{i:02}", "group": g, "category": category, "name": name}
    for g, (category, text) in GROUPS.items()
    for i, name in enumerate(text.split(), 1)
]
NAMES = [r["name"] for r in CATALOG]
PHASES = ["冰点", "修复", "发酵", "加速", "高潮", "分歧", "退潮"]


def avg(seq):
    values = [x for x in seq if x is not None]
    return fmean(values) if values else None


def div(a, b):
    return a / b if a is not None and b else None


def change(a, b):
    return a / b - 1 if a is not None and b else None


def diff(a, b):
    return a - b if a is not None and b is not None else None


def hhi(values):
    total = sum(values)
    return sum((x / total) ** 2 for x in values) if total else None


def rank(value, seq):
    return avg(x <= value for x in seq if x is not None) if value is not None else None


def win(seq):
    return avg(r["profit"] > 0 for r in seq)


def history_stats(seq, i):
    """不同席位同日同股只计一次，长短窗口按交易日截取。"""
    windows = [[r for r in seq if i - r["i"] < n] for n in (20, 60, 120, 250)]
    wins = list(map(win, windows))
    means = [avg(r["profit"] for r in w) for w in windows]
    values = [r["profit"] for r in seq]

    def run(sign):
        for j, v in enumerate(reversed(values)):
            if v * sign <= 0:
                return j
        return len(values) if values else None

    return [
        *wins,
        *means,
        median(values) if values else None,
        div(avg(v for v in values if v > 0), avg(-v for v in values if v < 0)),
        avg(v <= -5 for v in values),
        pstdev(values) if len(values) > 1 else None,
        avg(r["gap"] > 0 for r in seq),
        avg(r["next_limit"] for r in seq),
        avg(r["surge"] for r in seq),
        run(1),
        run(-1),
        diff(wins[0], wins[-1]),
        diff(means[0], means[-1]),
        len(seq),
        avg(r["excess"] for r in seq),
        (sum(v > 0 for v in values) + 10) / (len(values) + 20),
    ]


def style_stats(seq, i, style):
    """偏好用已观察交易。再次卖榜只计满三个后续交易日的历史事件。"""
    themes = [r["theme"] for r in seq if r["theme"]]
    recent = Counter(r["style"] for r in seq if i - r["i"] <= 20)
    prior = Counter(r["style"] for r in seq if i - r["i"] > 20)
    drift = (
        sum(
            abs(recent[k] / recent.total() - prior[k] / prior.total())
            for k in recent.keys() | prior.keys()
        )
        / 2
        if recent and prior
        else None
    )
    return [
        *[avg(r["traits"][j] for r in seq) for j in range(11)],
        hhi(Counter(themes).values()),
        avg(a != b for a, b in pairwise(themes)),
        avg(r["repeat"] for r in seq),
        avg(r["both"] for r in seq),
        avg(r["sold"] for r in seq if i - r["i"] > 3),
        avg(r["style"] == style for r in seq),
        drift,
    ]


def technical(s, i, days, bars, e, pool, streak):
    """原始日线只取当日及之前的连续有效窗口。"""
    path = [bars.get((s, d), {}) for d in days[max(0, i - 20) : i + 1]]
    b = path[-1]
    c = b["closing"]
    closes = [r.get("closing") for r in path]

    def complete(n):
        return len(closes) >= n and all(closes[-n:])

    mom = [change(c, closes[-n - 1]) if complete(n + 1) else None for n in (5, 10, 20)]
    bias = [change(c, avg(closes[-n:])) if complete(n) else None for n in (5, 20)]
    rsi = atr = position = None
    if complete(15):
        delta = [a - b0 for a, b0 in zip(closes[-14:], closes[-15:-1], strict=True)]
        rsi = div(sum(max(v, 0) for v in delta), sum(map(abs, delta)))
        if all(r.get("high") and r.get("low") for r in path[-14:]):
            atr = (
                avg(
                    max(r["high"], p) - min(r["low"], p)
                    for r, p in zip(path[-14:], closes[-15:-1], strict=True)
                )
                / c
            )
    if complete(20):
        position = div(c - min(closes[-20:]), max(closes[-20:]) - min(closes[-20:]))
    spread = diff(b.get("high"), b.get("low"))
    volume = (
        div(b["volume"], avg(r["volume"] for r in path[-6:-1]))
        if len(path) >= 6 and all(r.get("volume") for r in path[-6:])
        else None
    )
    stamp = pool.get("first_seal")
    minute = stamp.astimezone(ZONE) if stamp else None
    return [
        e["change_pct"],
        e["turnover"],
        *mom,
        *bias,
        rsi,
        atr,
        div(spread, b.get("previous_close") or b.get("reference_price")),
        volume,
        position,
        div(diff(b.get("high"), max(c, b.get("opening") or c)), spread),
        minute.hour * 60 + minute.minute - 570 if minute else None,
        pool.get("break_count"),
        streak,
    ]


def extras(e, pool, close, finance):
    """I 至 K 组。未采集、未披露的来源整项留空。"""
    flows = e.get("flows", {})
    main = flows.get("主力")
    cost = e.get("average_cost")
    chip = [
        e.get("profit_ratio"),
        change(close, cost),
        e.get("concentration"),
        div(diff(e.get("cost_high"), e.get("cost_low")), cost),
        *[flows.get(k) for k in ("主力", "超大单", "大单", "中单", "小单")],
        main * e["change_pct"] < 0
        if main is not None and e["change_pct"] is not None
        else None,
    ]
    cap = (
        e.get("float_cap")
        or pool.get("float_cap")
        or (e.get("extra") or {}).get("float_cap")
    )
    try:
        cap = float(cap) if cap else None
    except (TypeError, ValueError):
        cap = None
    metrics = [
        cap,
        e.get("market_cap") or pool.get("market_cap"),
        *[finance.get(k) for k in ("roe", "profit_yoy", "revenue_yoy", "gross_margin")],
        e.get("pe"),
        e.get("pb"),
    ]
    text = " ".join(e.get("notices", []))
    events = [
        any(word in text for word in words.split()) if text else None
        for words in (
            "减持",
            "解禁 解除限售",
            "问询 监管 处罚",
            "业绩预告",
            "诉讼 立案",
            "风险警示 退市",
        )
    ]
    return chip, metrics, events


class FactorBook:
    """单市场顺序扫描器。先结算、再生成当日截面，最后登记新披露。"""

    def __init__(self, days, bars, daily, pools, themes, context):
        self.days, self.bars, self.daily, self.pools, self.themes, self.ctx = (
            days,
            bars,
            daily,
            pools,
            themes,
            context,
        )
        self.buy = defaultdict(dict)
        self.sell = defaultdict(dict)
        self.stock = defaultdict(list)
        self.settled = {}
        self.returns = defaultdict(list)
        self.temperatures = {}
        self.count = 0
        self.events = {(i, s): e for i, d in enumerate(days) for s, e in daily[d]}

    def release(self, rows, i):
        """到期后才计算历史超额、次日涨停和 T+2 冲高。"""
        complete = [r for r in rows if "profit" in r]
        base = avg(r["profit"] for r in complete)
        for r in complete:
            s = r["symbol"]
            d = self.days[i - 1]
            r["next_limit"] = s in self.themes[d] if self.themes[d] else None
            r["surge"] = (
                self.bars[s, self.days[i]]["high"] / self.bars[s, d]["opening"] >= 1.05
            )
            r["excess"] = r["profit"] - base if len(complete) > 1 else None
            self.settled[r["i"], s] = r
            if r["codes"]:
                self.returns[i].append(r["profit"])

    def market(self, i):
        """当日涨跌、昨日晋级及近五日结算反馈。不可观察的分母不补零。"""
        d = self.days[i]
        prev = self.days[i - 1] if i else None
        summary = self.ctx.get(d, {}).get("summary", {})
        last = self.ctx.get(prev, {}).get("summary", {})
        breadth = div(summary.get("up"), summary.get("total"))
        counts = self.pools[d]
        up, down = (
            counts.get("涨停", summary.get("limit_up")),
            counts.get("跌停", summary.get("limit_down")),
        )
        failed = counts.get("炸板")
        broken = (
            div(failed, failed + up) if failed is not None and up is not None else None
        )
        height = max((h for _, h in self.themes[d].values() if h), default=None)
        old = self.themes.get(prev, {})

        def promotion(n):
            return (
                avg(
                    s in self.themes[d]
                    for s, (_, h) in old.items()
                    if h and min(h, 3) == n
                )
                if up is not None
                else None
            )

        def ret(s):
            yesterday = (
                self.ctx.get(d, {}).get("pool", {}).get("昨日涨停", {}).get(s, {})
            )
            if yesterday.get("change_pct") is not None:
                return yesterday["change_pct"]
            # 不能因某证券未来上榜而改变今天的历史涨停样本范围。
            if not self.stock.get(s):
                return None
            b = self.bars.get((s, d), {})
            if b.get("change_pct") is not None:
                return b["change_pct"]
            return change(b.get("closing"), self.bars.get((s, prev), {}).get("closing"))

        gains = [ret(s) for s, (_, h) in old.items() if h and h >= 3]
        mood = div(up, up + down) if up is not None and down is not None else None
        temp = avg([mood, breadth, diff(1, broken)])
        score = 100 * temp if temp is not None else None
        self.temperatures[d] = score
        phase = stage(
            score,
            diff(score, self.temperatures.get(prev)),
            breadth,
            100 * broken if broken is not None else None,
        )
        return [
            breadth,
            up,
            down,
            broken,
            height,
            promotion(1),
            promotion(2),
            promotion(3),
            avg(ret(s) for s in old),
            avg(ret(s) for s, (_, h) in old.items() if h and h >= 2),
            avg(ret(s) for s, _ in self.daily.get(prev, [])),
            avg(v for j in range(i - 4, i + 1) for v in self.returns[j]),
            avg(x <= -0.05 for x in gains if x is not None),
            change(summary.get("amount"), last.get("amount")),
            score,
            PHASES.index(phase) if phase in PHASES else None,
        ]

    def sector(self, i, row, e, peers):
        theme = row["theme"]
        d = row["day"]
        phase = row["phase"]
        conditional = avg(
            p["excess"] for p in peers if phase is not None and p["phase"] == phase
        )
        if not theme:
            return [None] * 10 + [conditional, None]
        members = [s for s, (t, _) in self.themes[d].items() if t == theme]
        high = max(
            (self.themes[d][s][1] for s in members if self.themes[d][s][1]),
            default=None,
        )
        pool = self.ctx.get(d, {}).get("pool", {}).get("涨停", {})
        facts = [pool.get(s, {}) for s in members]
        today = [x for s, x in self.daily[d] if s in members]
        n = len(members)
        duration = 0
        for day in reversed(self.days[: i + 1]):
            if not self.pools[day]["题材", theme]:
                break
            duration += 1
        yesterday = self.pools[self.days[i - 1]] if i else {}
        return [
            n,
            div(n, len(self.themes[d])),
            duration,
            n - yesterday.get(("题材", theme), 0) if yesterday.get("涨停") else None,
            high,
            diff(high, self.themes[d][row["symbol"]][1]),
            div(e["amount"], sum(x["amount"] for x in facts))
            if all(x.get("amount") for x in facts)
            else None,
            avg(x.get("turnover") for x in facts),
            div(sum(x["net"] for x in today), sum(x["amount"] for x in today)),
            len({c for x in today for c in x["buyers"] if len(self.buy[c]) >= 5}),
            conditional,
            avg(p["profit"] for p in peers if p["theme"] == theme),
        ]

    def relations(self, codes, sellers, inst, buyers):
        """共现按股票日去重，组合增量与只有一方参与时比较。"""
        pairs = []
        for a, b in combinations(codes, 2):
            x, y = self.buy[a].keys(), self.buy[b].keys()
            both = x & y
            shared = [self.settled[k] for k in both if k in self.settled]
            alone = [self.settled[k] for k in x ^ y if k in self.settled]
            gain = avg(r["profit"] for r in shared)
            pairs.append(
                [
                    len(both),
                    win(shared),
                    gain,
                    div(len(both), len(x | y)),
                    div(len(both) * self.count, len(x) * len(y)),
                    avg([div(len(both), len(x)), div(len(both), len(y))]),
                    diff(gain, avg(r["profit"] for r in alone)),
                ]
            )
        values = [avg(p[j] for p in pairs) for j in range(7)]
        reverse = avg(
            div(
                len(self.buy[a].keys() & self.sell[b].keys()),
                len(self.buy[a].keys() | self.sell[b].keys()),
            )
            for a in codes
            for b in sellers
        )
        return [
            *values[:6],
            bool(buyers) and inst > 0 if inst is not None else None,
            bool(buyers) and inst < 0 if inst is not None else None,
            values[6],
            reverse,
        ]

    def compute(self, row, e, f, market):
        """生成 A–K 有序向量，核验每组长度，确保缺失值不会挤占下一列。"""
        i, s, d = row["i"], row["symbol"], row["day"]
        codes = row["codes"]
        sellers = e.get("sellers", {})
        hist = {k for c in codes for k in self.buy[c] if i - k[0] < 250}
        # 多家共同参与时，同股收益只计一次；买后卖榜和双向行为分别按席位统计。
        observed = [
            self.buy[c][k] for k in sorted(hist) for c in codes if k in self.buy[c]
        ]
        peers = [self.settled[k] for k in sorted(hist) if k in self.settled]
        past = self.stock[s]
        prior = past[-1] if past else None
        prev = self.days[i - 1] if i else None
        pools = self.ctx.get(d, {}).get("pool", {})
        pool = pools.get("涨停", {}).get(s) or pools.get("炸板", {}).get(s, {})
        streak = self.themes[d].get(s, (None, None))[1]
        row["phase"] = market[-1]
        h = technical(s, i, self.days, self.bars, e, pool, streak)
        chip, j, k = extras(e, pool, row["close"], f)
        entries = e.get("rows", [])

        def side(which):
            return sorted(
                [
                    r[which]
                    for r in entries
                    if r[which] is not None
                    and any(a["side"] == which for a in r["details"])
                ],
                reverse=True,
            )

        b, l = side("buy"), side("sell")
        top = b[0] if b else None
        sell1 = l[0] if l else None
        amount = e["amount"]
        tot_b = e.get("buy") if e.get("buy") is not None else (sum(b) if b else None)
        tot_s = e.get("sell") if e.get("sell") is not None else (sum(l) if l else None)
        turnover = tot_b + tot_s if None not in (tot_b, tot_s) else None
        # 机构只按披露侧金额汇总，避免把同名匿名行跨侧配对。
        inst = [r for r in entries if "机构专用" in r["name"]]
        ib = [r["buy"] for r in inst if any(x["side"] == "buy" for x in r["details"])]
        il = [r["sell"] for r in inst if any(x["side"] == "sell" for x in r["details"])]
        net = sum(ib) - sum(il) if None not in ib + il and entries else None
        buy = {str(r["code"]): r for r in entries if str(r["code"]) in codes}
        sell = {str(r["code"]): r for r in entries if str(r["code"]) in sellers}
        active = {c for c in buy if len(self.buy[c]) >= 5}
        active_sell = {c for c in sell if len(self.sell[c]) >= 5}
        strong = set()
        for c in buy:
            seq = [self.settled[t] for t in self.buy[c] if t in self.settled]
            if len(seq) >= 20 and win(seq) >= 0.6:
                strong.add(c)
        row["core"] = max(buy, key=lambda c: buy[c]["buy"], default=None)

        row["sellers"] = list(sellers)
        row["net"] = e["net"]
        row["prior_exit"] = bool(prior and set(prior["codes"]) & set(sellers))
        row["traits"] = [
            streak == 1 if streak else None,
            streak == 2 if streak else None,
            streak >= 3 if streak else None,
            streak == market[4] if streak else None,
            h[6] > 0 if h[6] is not None else None,
            s in self.themes[self.days[i - 2]] and s not in self.themes[prev]
            if streak and i >= 2 and self.themes[prev]
            else None,
            s in self.ctx[prev]["pool"]["炸板"]
            if streak and self.ctx.get(prev, {}).get("pool", {}).get("炸板")
            else None,
            h[11] <= 0.25 if h[11] is not None else None,
            e["turnover"] >= 0.2 if e["turnover"] is not None else None,
            j[0] < 5e9 if j[0] else None,
            amount >= 1e9,
        ]
        a = history_stats(peers, i)
        style = style_stats(observed, i, row["style"])
        structure = [
            e["net"] / amount,
            div(tot_b, amount),
            div(tot_s, amount),
            div(tot_b, tot_s),
            div(top, sum(b)),
            div(sum(b[:3]), sum(b)),
            hhi(b),
            hhi(l),
            div(top, sell1),
            div(diff(tot_b, tot_s), turnover),
            div(net, amount),
            len(ib),
            len(il),
            div(sum(buy[c]["net"] for c in active), amount),
            len(active),
            div(sum(buy[c]["buy"] for c in strong), tot_b),
            div(
                sum(min(r["buy"], r["sell"]) for r in [*buy.values(), *sell.values()]),
                turnover,
            ),
            div(e["net"], j[0]),
            avg(
                rank(r["buy"], (x["buy"] for x in self.buy[c].values()))
                for c, r in buy.items()
            ),
            div(e["net"] - prior["net"], abs(prior["net"])) if prior else None,
        ]
        ability = win(
            [
                self.settled[t]
                for t in {t for c in sellers for t in self.buy[c]}
                if t in self.settled
            ]
        )
        exits = [
            self.settled[t]
            for t in {t for c in sellers for t in self.sell[c]}
            if t in self.settled
        ]
        negative = 0
        for r in [row, *reversed(past)]:
            if r["net"] >= 0 or i - r["i"] != negative:
                break
            negative += 1
        pressure = [
            ability,
            avg(x["profit"] < 0 for x in exits),
            div(sell1, amount),
            div(sum(sell[c]["sell"] for c in active_sell), tot_s),
            div(max(-net, 0), amount) if net is not None else None,
            div(len(set(prior["codes"]) & set(sell)), len(prior["codes"]))
            if prior
            else None,
            div(sell.get(prior["core"], {}).get("sell", 0), amount)
            if prior and prior["core"]
            else None,
            len(active_sell),
            negative,
            diff(win(peers), ability),
            avg(
                rank(r["sell"], (x["sell"] for x in self.sell[c].values()))
                for c, r in sell.items()
            ),
            avg(x["profit"] for x in exits if x["prior_exit"]),
        ]
        parts = [
            a,
            style,
            structure,
            pressure,
            self.relations(codes, sellers, net, active),
            market,
            self.sector(i, row, e, peers),
            h,
            chip,
            j,
            k,
        ]
        result = []
        for group, part in zip(GROUPS, parts, strict=True):
            if len(part) != len(GROUPS[group][1].split()):
                raise ValueError(group)
            result.extend(
                float(x) if x is not None and isfinite(x) else None for x in part
            )
        return result

    def observe(self, rows):
        """同日股票全部计算完毕后更新行为，不把未结算收益带入因子。"""
        for r in rows:
            key = r["i"], r["symbol"]
            for old in self.stock[r["symbol"]]:
                if r["i"] - old["i"] <= 3 and set(old["codes"]) & set(r["sellers"]):
                    for code in set(old["codes"]) & set(r["sellers"]):
                        self.buy[code][old["i"], old["symbol"]]["sold"] = True
            self.stock[r["symbol"]].append(r)
            self.count += 1
            e = self.events[key]
            for x in e.get("rows", []):
                code = str(x["code"])
                if code in r["codes"]:
                    self.buy[code][key] = {
                        **{name: r[name] for name in ("traits", "theme", "style", "i")},
                        "buy": x["buy"],
                        "both": (x["sell"] or 0) > 0,
                        "sold": False,
                        "repeat": any(
                            code in p["codes"] for p in self.stock[r["symbol"]][:-1]
                        ),
                    }
                if code in r["sellers"]:
                    self.sell[code][key] = {"sell": x["sell"]}
