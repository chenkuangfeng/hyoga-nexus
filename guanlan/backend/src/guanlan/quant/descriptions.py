"""按已注册公式说明计算口径，保持因子编号与模型输入列不变。"""

import ast
import re

PRICE = {
    "OPEN": "开盘价",
    "HIGH": "最高价",
    "LOW": "最低价",
    "CLOSE": "收盘价",
    "VWAP": "成交量加权均价",
    "VOLUME": "成交量",
}
CANDLE = {
    "KMID": "收盘价与开盘价之差",
    "KLEN": "最高价与最低价之差",
    "KUP": "上影线长度",
    "KLOW": "下影线长度",
    "KSFT": "收盘价到最低价的距离减去最高价到收盘价的距离",
}
ROLL = {
    "ROC": "{n} 个交易日前的收盘价除以今日收盘价，比值小于 1 表示期间上涨",
    "MA": "近 {n} 日平均收盘价除以今日收盘价",
    "STD": "近 {n} 日收盘价标准差除以今日收盘价，衡量价格离散程度",
    "BETA": "近 {n} 日收盘价对时间的回归斜率除以今日收盘价",
    "RSQR": "近 {n} 日收盘价线性趋势的拟合优度，越接近 1 趋势越接近直线",
    "RESI": "今日收盘价偏离近 {n} 日回归趋势线的差值除以今日收盘价",
    "MAX": "近 {n} 日最高价除以今日收盘价",
    "MIN": "近 {n} 日最低价除以今日收盘价",
    "QTLU": "近 {n} 日收盘价的 80% 分位数除以今日收盘价",
    "QTLD": "近 {n} 日收盘价的 20% 分位数除以今日收盘价",
    "RANK": "今日收盘价在近 {n} 日收盘价中的百分位排名",
    "RSV": "今日收盘价在近 {n} 日最低价至最高价区间的相对位置",
    "IMAX": "近 {n} 日最高价首次出现的日序除以窗口长度，越大越靠近今天",
    "IMIN": "近 {n} 日最低价首次出现的日序除以窗口长度，越大越靠近今天",
    "IMXD": "近 {n} 日最高价与最低价首次出现的日序差除以窗口长度，正值表示高点较晚",
    "CORR": "近 {n} 日收盘价与成交量加一后取对数的相关系数",
    "CORD": "近 {n} 日收盘价日比值与成交量日比值加一后取对数的相关系数",
    "CNTP": "近 {n} 日收盘上涨的交易日占比",
    "CNTN": "近 {n} 日收盘下跌的交易日占比",
    "CNTD": "近 {n} 日上涨日占比减去下跌日占比",
    "VMA": "近 {n} 日平均成交量除以今日成交量",
    "VSTD": "近 {n} 日成交量标准差除以今日成交量",
    "WVMA": "近 {n} 日每日涨跌幅绝对值与成交量乘积的标准差除以其均值",
}
# TA-Lib 的一个函数可以返回多列，按输出列进一步区分。
TA = dict(
    item.split(":", 1)
    for item in [
        "HT_DCPERIOD:希尔伯特变换估计的主导周期长度",
        "HT_DCPHASE:主导周期相位",
        "HT_PHASOR:希尔伯特相量",
        "HT_SINE:周期正弦波",
        "HT_TRENDMODE:趋势模式标记，区分趋势与周期",
        "ADD:最高价与最低价之和",
        "DIV:最高价除以最低价",
        "MAX:窗口内最大收盘价",
        "MAXINDEX:最大收盘价所在位置",
        "MIN:窗口内最小收盘价",
        "MININDEX:最小收盘价所在位置",
        "MINMAX:收盘价极值",
        "MINMAXINDEX:收盘价极值的位置",
        "MULT:最高价乘以最低价",
        "SUB:最高价减最低价",
        "SUM:窗口内收盘价之和",
        "ACOS:收盘价反余弦",
        "ASIN:收盘价反正弦",
        "ATAN:收盘价反正切",
        "CEIL:收盘价向上取整",
        "COS:收盘价余弦",
        "COSH:收盘价双曲余弦",
        "EXP:以收盘价为指数的自然指数函数",
        "FLOOR:收盘价向下取整",
        "LN:收盘价自然对数",
        "LOG10:收盘价常用对数",
        "SIN:收盘价正弦",
        "SINH:收盘价双曲正弦",
        "SQRT:收盘价平方根",
        "TAN:收盘价正切",
        "TANH:收盘价双曲正切",
        "ADX:平均趋向指数，衡量趋势强度",
        "ADXR:平均趋向指数与其滞后值的均值",
        "APO:快慢均线之差",
        "AROON:阿隆指标，衡量近期极值出现的时间",
        "AROONOSC:阿隆上行线减下行线",
        "BOP:开收盘价差相对日内振幅的多空力量",
        "CCI:典型价格偏离均值的程度",
        "CMO:钱德动量摆动指标",
        "DX:正负方向指标的相对差异",
        "MACD:指数均线收敛与发散",
        "MACDEXT:可选均线类型的快慢线差",
        "MACDFIX:固定快慢周期的指数均线差",
        "MFI:价格与成交量共同衡量的资金流强弱",
        "MINUS_DI:负向趋势强度",
        "MINUS_DM:向下方向运动量",
        "MOM:收盘价相对历史收盘价的差额",
        "PLUS_DI:正向趋势强度",
        "PLUS_DM:向上方向运动量",
        "PPO:快慢均线差占慢均线的百分比",
        "ROC:收盘价变动百分数",
        "ROCP:收盘价变动比例，以小数表示",
        "ROCR:当前收盘价与历史收盘价之比",
        "ROCR100:收盘价比值乘以一百",
        "RSI:相对强弱指数，比较上涨和下跌幅度",
        "STOCH:慢速随机指标",
        "STOCHF:快速随机指标",
        "STOCHRSI:相对强弱指数在窗口内的相对位置",
        "TRIX:三重指数均线的一日变化率",
        "ULTOSC:多周期买盘压力与真实波幅之比",
        "WILLR:威廉指标，衡量收盘价距区间高点的位置",
        "BBANDS:布林带，围绕均线按标准差设置通道",
        "DEMA:双指数移动平均线",
        "EMA:指数移动平均线",
        "HT_TRENDLINE:希尔伯特瞬时趋势线",
        "KAMA:考夫曼自适应均线",
        "MA:收盘价移动平均线",
        "MAMA:梅萨自适应均线",
        "MAVP:变周期均线，本地周期固定为14日",
        "MIDPOINT:窗口内最高与最低收盘价的中点",
        "MIDPRICE:窗口内最高价与最低价的中点",
        "SAR:抛物线转向指标",
        "SAREXT:扩展抛物线转向指标",
        "SMA:简单移动平均线",
        "T3:蒂尔森三重平滑均线",
        "TEMA:三重指数移动平均线",
        "TRIMA:三角移动平均线",
        "WMA:线性加权移动平均线",
        "AVGPRICE:开高低收四价平均值",
        "MEDPRICE:最高价与最低价的中点",
        "TYPPRICE:最高价、最低价和收盘价的均值",
        "WCLPRICE:收盘价双倍加权的高低收均价",
        "BETA:最高价与最低价变动率之间的贝塔系数",
        "CORREL:最高价与最低价的相关系数",
        "LINEARREG:收盘价线性回归线的当前拟合值",
        "LINEARREG_ANGLE:收盘价回归线的倾角",
        "LINEARREG_INTERCEPT:收盘价回归线的截距",
        "LINEARREG_SLOPE:收盘价回归线的斜率",
        "STDDEV:收盘价标准差",
        "TSF:线性回归外推下一期的价格",
        "VAR:收盘价方差",
        "ATR:平均真实波幅，计入隔夜跳空",
        "NATR:平均真实波幅占收盘价的百分比",
        "TRANGE:当日真实波幅",
        "AD:根据收盘位置和成交量累计的集散线",
        "ADOSC:集散线快慢指数均线差",
        "OBV:按收盘涨跌方向累加或扣减成交量的能量潮",
    ]
)
PATTERNS = dict(
    item.split(":")
    for item in [
        "2CROWS:两只乌鸦",
        "3BLACKCROWS:三只乌鸦",
        "3INSIDE:三内部升降",
        "3LINESTRIKE:三线打击",
        "3OUTSIDE:三外部升降",
        "3STARSINSOUTH:南方三星",
        "3WHITESOLDIERS:三白兵",
        "ABANDONEDBABY:弃婴",
        "ADVANCEBLOCK:前进受阻",
        "BELTHOLD:捉腰带",
        "BREAKAWAY:脱离",
        "CLOSINGMARUBOZU:收盘光头光脚",
        "CONCEALBABYSWALL:藏婴吞没",
        "COUNTERATTACK:反击",
        "DARKCLOUDCOVER:乌云盖顶",
        "DOJI:十字星",
        "DOJISTAR:十字星转折",
        "DRAGONFLYDOJI:蜻蜓十字",
        "ENGULFING:吞没",
        "EVENINGDOJISTAR:黄昏十字星",
        "EVENINGSTAR:黄昏之星",
        "GAPSIDESIDEWHITE:跳空并列阳线",
        "GRAVESTONEDOJI:墓碑十字",
        "HAMMER:锤头",
        "HANGINGMAN:上吊线",
        "HARAMI:孕线",
        "HARAMICROSS:十字孕线",
        "HIGHWAVE:高浪线",
        "HIKKAKE:陷阱",
        "HIKKAKEMOD:修正陷阱",
        "HOMINGPIGEON:家鸽",
        "IDENTICAL3CROWS:相同三只乌鸦",
        "INNECK:颈内线",
        "INVERTEDHAMMER:倒锤头",
        "KICKING:反冲",
        "KICKINGBYLENGTH:按实体长度判断反冲",
        "LADDERBOTTOM:梯底",
        "LONGLEGGEDDOJI:长脚十字",
        "LONGLINE:长实体",
        "MARUBOZU:光头光脚",
        "MATCHINGLOW:相同低价",
        "MATHOLD:铺垫",
        "MORNINGDOJISTAR:早晨十字星",
        "MORNINGSTAR:早晨之星",
        "ONNECK:颈上线",
        "PIERCING:刺透",
        "RICKSHAWMAN:黄包车夫",
        "RISEFALL3METHODS:上升或下降三法",
        "SEPARATINGLINES:分离线",
        "SHOOTINGSTAR:射击之星",
        "SHORTLINE:短实体",
        "SPINNINGTOP:纺锤线",
        "STALLEDPATTERN:停滞",
        "STICKSANDWICH:夹心线",
        "TAKURI:探水竿",
        "TASUKIGAP:跳空并列阴阳线",
        "THRUSTING:插入线",
        "TRISTAR:三星",
        "UNIQUE3RIVER:奇特三川底",
        "UPSIDEGAP2CROWS:向上跳空两只乌鸦",
        "XSIDEGAP3METHODS:跳空三法",
    ]
)
OUTPUT = dict(
    item.split(":")
    for item in [
        "inphase:同相分量",
        "quadrature:正交分量",
        "sine:正弦分量",
        "leadsine:领先正弦",
        "min:最低值",
        "max:最高值",
        "minidx:最低点位置",
        "maxidx:最高点位置",
        "aroondown:下行线",
        "aroonup:上行线",
        "macd:快慢线差",
        "macdsignal:信号线",
        "macdhist:快慢线差与信号线之差",
        "slowk:慢速K线",
        "slowd:慢速D线",
        "fastk:快速K线",
        "fastd:快速D线",
        "upperband:上轨",
        "middleband:中轨",
        "lowerband:下轨",
        "mama:主线",
        "fama:跟随线",
    ]
)
OPS = dict(
    item.split(":")
    for item in [
        "abs:绝对值",
        "log:自然对数",
        "sign:符号",
        "cs_rank:当日截面百分位",
        "cs_scale:按当日绝对值之和归一化",
        "ts_max:最大值",
        "ts_min:最小值",
        "ts_argmax:最大值位置",
        "ts_argmin:最小值位置",
        "ts_corr:相关系数",
        "ts_cov:协方差",
        "ts_decay_linear:线性加权均值",
        "ts_mean:平均值",
        "ts_product:连乘积",
        "ts_rank:时间序列百分位",
        "ts_std:标准差",
        "ts_sum:总和",
        "ts_less:取较小值",
        "ts_greater:取较大值",
        "pow1:带符号乘幂",
        "pow2:带符号条件乘幂",
    ]
)


def explain(node):
    """仅遍历内部 Alpha101 语法树，不执行用户表达式。"""
    if isinstance(node, ast.Compare):
        return (
            f"（{explain(node.left)}小于{explain(node.comparators[0])}时为1，否则为0）"
        )
    if isinstance(node, ast.Name):
        return PRICE[node.id.upper()]
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.UnaryOp):
        return "负" + explain(node.operand)
    if isinstance(node, ast.BinOp):
        op = {ast.Add: "加", ast.Sub: "减", ast.Mult: "乘", ast.Div: "除以"}[
            type(node.op)
        ]
        return f"（{explain(node.left)}{op}{explain(node.right)}）"
    name = node.func.id
    a = list(map(explain, node.args))
    if name in ("quesval", "quesval2"):
        return f"（若{a[0]}小于{a[1]}则取{a[2]}，否则取{a[3]}）"
    if name == "ts_delay":
        return f"{a[1]}日前的{a[0]}"
    if name == "ts_delta":
        return f"{a[0]}的{a[1]}日差额"
    period = ""
    if name.startswith("ts_") and name not in ("ts_less", "ts_greater"):
        period = f"近{a.pop()}日"
    return period + OPS[name] + "（" + "、".join(a) + "）"


def describe(key, formula):
    """给每个可选输出列生成可检索的独立说明。"""
    if key.startswith("dragon."):
        prefix = {
            "A": "买方席位历史表现",
            "B": "席位参与风格",
            "C": "当日榜单资金分布",
            "D": "卖方席位抛压",
            "E": "席位共现关系",
            "F": "全市场当日情绪，同日各股共享，不参与截面排序",
            "G": "股票所属题材表现",
            "H": "上榜股票量价形态",
            "I": "上榜股票筹码和资金",
            "J": "上榜股票规模与财务",
            "K": "上榜股票公告风险",
        }[key[7]]
        return f"{prefix}，观察{formula}。仅用于龙虎榜样本。"
    if key.startswith("TA."):
        _, name, out = key.split(".")
        if name.startswith("CDL"):
            return f"识别{PATTERNS[name[3:]]}形态，零表示未识别，非零为形态标记。"
        return TA[name] + ("，输出" + OUTPUT[out] if out in OUTPUT else "") + "。"
    if key.startswith("alpha"):
        return explain(ast.parse(formula, mode="eval").body) + "。"
    if key.startswith("A360."):
        field, n = re.fullmatch(r"([A-Z]+)(\d+)", key[5:]).groups()
        return (
            (f"{n} 个交易日前" if int(n) else "今日")
            + "的"
            + PRICE[field]
            + "除以今日"
            + ("成交量" if field == "VOLUME" else "收盘价")
            + "。"
        )
    if "." in key:
        return (
            {
                "VAL": "按当日估值记录读取",
                "FIN": "在披露日之后使用最近可见报告期的",
                "FLOW": "按当日主力资金分档读取",
            }[key.split(".")[0]]
            + formula
            + "。"
        )
    if key.rstrip("2") in CANDLE:
        return (
            CANDLE[key.rstrip("2")]
            + "除以"
            + ("当日最高价与最低价之差" if key.endswith("2") else "开盘价")
            + "。"
        )
    prefix, n = re.fullmatch(r"([A-Z]+)(\d+)", key).groups()
    if n == "0":
        return PRICE[prefix] + "除以当日收盘价。"
    if "SUM" in prefix:
        return (
            f"近 {n} 日"
            + ("成交量" if prefix.startswith("V") else "收盘价")
            + {"P": "增加量之和", "N": "减少量绝对值之和", "D": "净变化量"}[prefix[-1]]
            + "除以逐日变化绝对值之和。"
        )
    return ROLL[prefix].format(n=n) + "。"
