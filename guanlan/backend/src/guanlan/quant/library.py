"""列别名、原始模板与本地扩展。依赖仅按实际使用列展开。"""

import numpy as np
import pandas as pd

from ..selection.store import Gap
from .formula_bank import FORMULAS

ALIASES = {
    **{f"A360.{x}0": x + "0" for x in ("OPEN", "HIGH", "LOW", "VWAP")},
    **{f"A360.CLOSE{n}": f"ROC{n}" for n in (5, 10, 20, 30)},
    "TA.MINMAX.max": "TA.MAX.real",
    "TA.MINMAX.min": "TA.MIN.real",
    "TA.MINMAXINDEX.maxidx": "TA.MAXINDEX.integer",
    "TA.MINMAXINDEX.minidx": "TA.MININDEX.integer",
    "TA.MA.real": "TA.SMA.real",
}
WARNINGS = {
    "A360.CLOSE0": "常量",
    "A360.VOLUME0": "近似常量",
    "TA.ACOS.real": "股价常超出定义域",
    "TA.ASIN.real": "股价常超出定义域",
    **{f"TA.{k}.real": "原始价格尺度可能导致溢出" for k in ("COSH", "SINH", "EXP")},
}
LOCAL = {
    "RISK.HURST100": ("100日内2至19日价差标准差对滞后期的双对数斜率", ""),
    "RISK.FISHER10": ("十日中间价区间位置经递推平滑后的费舍尔变换", ""),
    "RISK.VORTEX14": ("14日正负涡旋指标之差，按真实波幅归一化", ""),
    "RISK.CHOP14": ("14日真实波幅和与区间振幅之比的对数震荡指数", ""),
    "VALUE.EP": ("盈利收益率，正市盈率的倒数", "VAL.pe"),
    "VALUE.BP": ("账面市值比，正市净率的倒数", "VAL.pb"),
    "VALUE.PE250": ("近250日市盈率时间分位", "VAL.pe"),
    "QUALITY.ROE60": ("近60交易日已披露净资产收益率标准差", "FIN.roe"),
    "QUALITY.GROWTH": ("营收同比相对60日前的变化", "FIN.revenue_yoy"),
    "FLOW.NET5": ("近5日主力累计净流入", "FLOW.net"),
    "FLOW.NET20": ("近20日主力累计净流入", "FLOW.net"),
    "FLOW.ACC": ("近5日净流入减此前5日净流入", "FLOW.net"),
    "FLOW.CONT5": ("最近5日主力净流入天数", "FLOW.net"),
    "FLOW.CAP": ("五日主力净流入占当日流通市值比例", "FLOW.net VAL.float_cap"),
    "FLOW.DIV": ("五日主力净流入占比均值排名减五日涨幅排名", "FLOW.net_ratio"),
    "RISK.BETA60": ("近60日相对同池等权收益的贝塔", "market"),
    "RISK.DOWN20": ("近20日负收益的均方根", ""),
    "RISK.DD20": ("近20日窗口内最大回撤幅度", ""),
    "RISK.SKEW20": ("近20日收益偏度", ""),
    "RISK.KURT20": ("近20日收益超额峰度", ""),
    "RISK.AMI20": ("近20日绝对收益与成交金额之比的均值", "amount"),
    "RISK.GAP": ("当日开盘相对前收跳空幅度", ""),
    "SECTOR.RANK20": ("20日涨幅在历史行业内的排名分位", "sector"),
    "SECTOR.EXCESS20": ("20日涨幅减行业平均涨幅", "sector"),
    "SECTOR.BREADTH": ("所属行业当日上涨家数占比", "sector"),
    "LIMIT.COUNT20": ("近20日收盘涨停次数", "limit"),
    "LIMIT.BREAK20": ("近20日触及涨停但未封住的天数", "limit"),
    "LIMIT.STREAK": ("连续收盘涨停天数，最多回看60日", "limit"),
    "SENT.BREADTH": ("同池上涨家数占比，同日共享，仅作市场状态", "market"),
    "SENT.LIMIT": ("同池涨停占比，同日共享，仅作市场状态", "limit"),
}


def requirements(key):
    """列出实际需要的时点数据。"""
    if key.startswith("X."):
        from .custom import dependencies

        return dependencies(key)
    if key in LOCAL:
        return set(LOCAL[key][1].split())
    if key == "alpha56":
        return {"VAL.market_cap"}
    if key in FORMULAS:
        if key.startswith("alpha"):
            return {"sector"}
        if key == "GTJA.030":
            return {"VAL.market_cap", "VAL.pb", "market"}
        formula = FORMULAS[key]
        return {
            label
            for token, label in [("BANCHMARK", "index"), ("AMOUNT", "amount")]
            if token in formula
        }
    return set()


def prepare(db, inputs, keys):
    """行业分组按快照生效；风格组合只用昨日暴露，三因子为本地代理序列。"""
    f, raw, eligible = inputs
    keys = {k for k in keys if k}
    need = set().union(*(requirements(k) for k in keys))
    days = eligible.index

    def broadcast(x):
        return pd.DataFrame(
            np.broadcast_to(x.to_numpy()[:, None], eligible.shape),
            index=days,
            columns=eligible.columns,
        )

    if "amount" in need:
        f["amount"] = raw["amount"]
    if "sector" in need:
        from .ranking import industries

        groups = industries(db, days)
        if not any(groups.values()):
            raise Gap("缺少同期历史行业成分")
        f["sector"] = pd.DataFrame(
            [[groups[d].get(s[3:]) for s in eligible.columns] for d in days],
            index=days,
            columns=eligible.columns,
        )
    if "index" in need:
        rows = db.execute(
            """SELECT business_date,open,close FROM index_daily_bar WHERE index_id='SH.000300' AND business_date BETWEEN %s AND %s AND return_type='price' ORDER BY updated_at,id""",
            (days[0], days[-1]),
        ).fetchall()
        if not rows:
            raise Gap("缺少同期沪深300指数日线")
        for col in ("open", "close"):
            f["banchmarkindex" + col] = broadcast(
                pd.Series(
                    {r["business_date"]: float(r[col]) for r in rows if r[col]},
                    dtype=float,
                ).reindex(days)
            )
    if "limit" in need:
        cap = pd.DataFrame(np.nan, index=days, columns=eligible.columns)
        for r in db.stream_facts(
            "security_status",
            "SELECT business_date,symbol,limit_up FROM security_status WHERE business_date BETWEEN ? AND ?",
            [days[0], days[-1]],
            lo=days[0],
            hi=days[-1],
        ):
            if r["symbol"] in cap and r["business_date"] in days and r["limit_up"]:
                cap.at[r["business_date"], r["symbol"]] = float(r["limit_up"])
        if not cap.notna().any().any():
            raise Gap("缺少同期涨停价")
        f["limit"] = (
            (raw["close"] >= cap - 1e-6)
            .astype(float)
            .where(cap.notna() & raw["close"].notna())
        )
        f["broken"] = (
            (raw["high"] >= cap - 1e-6)
            .astype(float)
            .where(f["limit"] == 0, 0)
            .where(f["limit"].notna())
        )
        f["sent.limit"] = broadcast(f["limit"].where(eligible).mean(axis=1))
    if "market" in need:
        r = (
            f["close"]
            .pct_change(fill_method=None)
            .where(eligible.shift(fill_value=False))
        )
        f["mkt"] = broadcast(r.mean(axis=1))
        f["sent.breadth"] = broadcast((r > 0).where(r.notna()).mean(axis=1))
        if "GTJA.030" in keys:
            for key, col in (("smb", "VAL.market_cap"), ("hml", "VAL.pb")):
                ranks = (
                    f[col]
                    .where(f[col] > 0)
                    .shift()
                    .where(r.notna())
                    .rank(axis=1, pct=True)
                )
                f[key] = broadcast(
                    r.where(ranks <= 0.3).mean(axis=1)
                    - r.where(ranks > 0.7).mean(axis=1)
                )


def local(key, f):
    """返回交易日乘证券的原始特征，未加载依赖时不使用伪造值。"""
    c = f["close"]
    if requirements(key) - f.keys() - {"market"}:
        return c * np.nan
    if key.startswith("SENT."):
        return f.get(key.lower(), c * np.nan)
    if key.startswith("FLOW."):
        if key == "FLOW.DIV":
            return f["FLOW.net_ratio"].rolling(5).mean().rank(
                axis=1, pct=True
            ) - c.pct_change(5, fill_method=None).rank(axis=1, pct=True)
        x = f["FLOW.net"]
        if key == "FLOW.CONT5":
            return (x > 0).where(x.notna()).rolling(5).sum()
        flow = x.rolling(20 if key == "FLOW.NET20" else 5).sum()
        if key == "FLOW.ACC":
            return flow - flow.shift(5)
        if key == "FLOW.CAP":
            return flow / f["VAL.float_cap"].where(f["VAL.float_cap"] > 0)
        return flow
    if key.startswith("LIMIT."):
        if key == "LIMIT.STREAK":
            x = f["limit"]
            count = x.copy()
            for i in range(1, len(x)):
                count.iloc[i] = (count.iloc[i - 1].fillna(0) + 1) * x.iloc[i]
            return count.clip(upper=60)
        return f["broken" if key == "LIMIT.BREAK20" else "limit"].rolling(20).sum()
    if key.startswith(("VALUE.", "QUALITY.")):
        x = f[LOCAL[key][1]]
        if key == "VALUE.PE250":
            return x.rolling(250).rank(pct=True)
        if key == "QUALITY.ROE60":
            return x.rolling(60).std()
        if key == "QUALITY.GROWTH":
            return x.diff(60)
        return 1 / x.where(x > 0)
    r = c.pct_change(fill_method=None)
    if key.startswith("SECTOR."):
        values = (
            (r > 0).where(r.notna())
            if key.endswith("BREADTH")
            else c.pct_change(20, fill_method=None)
        )
        out = c * np.nan
        for d, row in values.iterrows():
            groups = row.groupby(f["sector"].loc[d])
            avg = groups.transform("mean")
            out.loc[d] = (
                groups.rank(pct=True)
                if key.endswith("RANK20")
                else avg
                if key.endswith("BREADTH")
                else row - avg
            )
        return out
    if key == "RISK.HURST100":
        lags = np.arange(2, 20)
        log = np.log(lags)
        weights = (log - log.mean()) / np.sum((log - log.mean()) ** 2)
        return sum(
            np.log(c.diff(int(n)).rolling(100 - int(n)).std(ddof=0)) * w
            for n, w in zip(lags, weights, strict=True)
        )
    if key == "RISK.FISHER10":
        mid = (f["high"] + f["low"]) / 2
        low = mid.rolling(10).min()
        pos = 2 * (mid - low) / (mid.rolling(10).max() - low) - 1
        smooth = pos.ewm(alpha=0.33, adjust=False).mean().clip(-0.999, 0.999)
        return (2 * np.arctanh(smooth).ewm(alpha=0.5, adjust=False).mean()).where(
            pos.notna()
        )
    if key in ("RISK.VORTEX14", "RISK.CHOP14"):
        hi, lo = f["high"], f["low"]
        tr = (np.maximum(hi, c.shift()) - np.minimum(lo, c.shift())).rolling(14).sum()
        if key == "RISK.CHOP14":
            return (
                100
                * np.log(tr / (hi.rolling(14).max() - lo.rolling(14).min()))
                / np.log(14)
            )
        return ((hi - lo.shift()).abs() - (lo - hi.shift()).abs()).rolling(
            14
        ).sum() / tr
    if key == "RISK.BETA60":
        m = f.get("mkt", c * np.nan)
        return r.rolling(60).cov(m) / m.rolling(60).var()
    if key == "RISK.DOWN20":
        return (r.clip(upper=0) ** 2).rolling(20).mean() ** 0.5
    if key == "RISK.DD20":
        return c.rolling(20).apply(
            lambda a: 1 - np.min(a / np.maximum.accumulate(a)), raw=True
        )
    if key == "RISK.SKEW20":
        return r.rolling(20).skew()
    if key == "RISK.KURT20":
        return r.rolling(20).kurt()
    if key == "RISK.AMI20":
        return (r.abs() / f["amount"].where(f["amount"] > 0)).rolling(20).mean()
    if key == "RISK.GAP":
        return f["open"] / c.shift() - 1
    raise ValueError("无效扩展列")
