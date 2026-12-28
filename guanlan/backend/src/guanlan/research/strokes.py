"""连续日、周或月 K 的笔级结构。只在后续证据到齐时冻结端点。"""


def _merge(previous, current, direction):
    """按进入包含区的方向合并，分别追踪最高和最低价的真实日期。"""
    for k in ("high", "low"):
        if direction * (current[k] - previous[k]) > 0:
            previous[k] = current[k]
            previous[k + "_day"] = current[k + "_day"]


def _accept(points, pivot):
    """同向仅更新更极端的候选，反向要求两个中心之间至少三根独立 K 线。"""
    if not points:
        points.append(pivot)
        return
    last = points[-1]
    sign = pivot["sign"]
    if sign == last["sign"]:
        if sign * (pivot["price"] - last["price"]) > 0:
            # 后续更极端的候选不能移动前一笔首次取得反向证据的日期。
            pivot["proof"] = last["proof"]
            points[-1] = pivot
    elif pivot["index"] - last["index"] >= 4 and all(
        sign * (pivot[k] - last[k]) > 0 for k in ("high", "low")
    ):
        points.append(pivot)


def analyze_strokes(bars):
    """返回最近确认笔、活动分型与最近三笔交集。输入严格按周期升序，断档由调用方重置。"""
    merged, points = [], []
    direction = 0
    for bar in bars:
        raw = {k: float(bar[k]) for k in ("high", "low")}
        raw.update(high_day=bar["day"], low_day=bar["day"])
        if merged:
            prev = merged[-1]
            dh, dl = raw["high"] - prev["high"], raw["low"] - prev["low"]
            if dh * dl <= 0:
                # 起始段尚无方向，用外包范围等待首次方向明确。
                if not direction:
                    for k, replace in (("high", dh > 0), ("low", dl < 0)):
                        if replace:
                            prev[k], prev[k + "_day"] = raw[k], bar["day"]
                else:
                    _merge(prev, raw, direction)
                continue
            direction = 1 if dh > 0 else -1
        merged.append(raw)
        if len(merged) < 4:
            continue
        # 末根仍可能被包含合并，仅检查已固定的前三根。
        a, b, c = merged[-4:-1]
        for sign, key in ((1, "high"), (-1, "low")):
            if all(sign * (b[k] - r[k]) > 0 for r in (a, c) for k in ("high", "low")):
                _accept(
                    points,
                    dict(
                        b,
                        sign=sign,
                        index=len(merged) - 3,
                        price=b[key],
                        day=b[key + "_day"],
                        seen=bar.get("confirmed", bar["day"]),
                        proof=bar.get("confirmed", bar["day"]),
                    ),
                )
    strokes = []
    for start, end, proof in zip(points, points[1:], points[2:]):
        strokes.append(
            {
                "start": start["day"],
                "end": end["day"],
                "confirmed": proof["proof"],
                "first": start["price"],
                "last": end["price"],
            }
        )
    zone = None
    if len(strokes) >= 3:
        last = strokes[-3:]
        low = max(min(s["first"], s["last"]) for s in last)
        high = min(max(s["first"], s["last"]) for s in last)
        if low < high:
            zone = {"low": low, "high": high, "confirmed": last[-1]["confirmed"]}
    return {
        "count": len(strokes),
        "recent": strokes[-3:],
        "zone": zone,
        "candidate": {k: points[-1][k] for k in ("day", "price", "sign", "seen")}
        if points
        else None,
    }
