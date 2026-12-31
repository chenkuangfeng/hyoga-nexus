"""内置选股草稿仅依赖历史量价，使用与用户策略相同的校验、排名和成交逻辑。"""

from .strategy import Condition, Recipe, Weight


def _group(rows, join="全部"):
    return Condition(
        join=join, children=[Condition(field=k, op=op, value=v) for k, op, v in rows]
    )


def _template(name, scenario, entry, exit_rules, weights, interval=1, holding=0):
    """成交额以万元计，涨幅使用小数，排名权重按绝对值和归一化。"""
    return Recipe(
        name=name,
        scenario=scenario,
        kind="多因子",
        amount=5000,
        age=60,
        entry=_group(entry),
        exit=_group(exit_rules, "任一"),
        interval=interval,
        holding=holding,
        weights=[Weight(field=k, weight=v) for k, v in weights],
    )


# 20日涨幅越大动量越强。ROC5 为五日前收盘价除以现价，越大表示回撤越深。
TEMPLATES = (
    _template(
        "放量突破",
        "收盘突破此前20日最高价，量比至少2，按放量与动量排名。跌破20日均线退出。",
        [("close", ">", "前20日最高"), ("量比", ">=", 2)],
        [("close", "<", "均价20")],
        [("量比", 6), ("20日涨幅", 4)],
    ),
    _template(
        "均线金叉",
        "5日均线上穿20日均线，按20日涨幅和成交额排序。死叉退出。",
        [("均价5", "上穿", "均价20")],
        [("均价5", "下穿", "均价20")],
        [("20日涨幅", 7), ("amount", 3)],
    ),
    _template(
        "趋势缩量回踩",
        "20日均线高于60日均线，缩量回到5日线下方且守住20日线。跌破20日线退出。",
        [
            ("均价20", ">", "均价60"),
            ("close", "<", "均价5"),
            ("close", ">=", "均价20"),
            ("量比", "<", 1),
        ],
        [("close", "<", "均价20")],
        [("20日涨幅", 6), ("量比", -4)],
    ),
    _template(
        "超跌反转",
        "20日跌幅至少10%，当日收阳，优先近期回撤较深且放量的股票。回到20日线或持有10日退出。",
        [("20日涨幅", "<=", -0.1), ("close", ">", "open")],
        [("close", ">=", "均价20")],
        [("ROC5", 6), ("量比", 4)],
        holding=10,
    ),
    _template(
        "低波动动量",
        "每5个交易日选取近20日上涨且站上20日均线的股票，兼顾动量与低波动。",
        [("20日涨幅", ">", 0), ("close", ">", "均价20")],
        [("close", "<", "均价20")],
        [("20日涨幅", 5), ("波动率", -5)],
        5,
    ),
    _template(
        "多因子均衡",
        "每5个交易日从60日均线上方的股票中，按动量、低波动和流动性综合排名。",
        [("close", ">", "均价60")],
        [("close", "<", "均价60")],
        [("20日涨幅", 4), ("波动率", -3), ("amount", 3)],
        5,
    ),
)
