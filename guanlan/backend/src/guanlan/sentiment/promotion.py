"""前交易日固定涨停组的逐股判断及收益统计。"""

from collections import defaultdict
from statistics import mean, median


def _status(level: int, today: dict) -> tuple[str, str | None, dict]:
    """只用明确的榜单证据判断，避免把缺采和停牌当成断板。"""
    up = today.get("涨停")
    failed = today.get("炸板") or today.get("跌停")
    follow = today.get("昨日涨停")
    if up and failed:
        return "排除", "封板状态冲突", {}
    if follow and follow["prev_streak"] not in (None, level):
        return "排除", "昨日板数冲突", {}
    if up:
        if up["streak"] != level + 1:
            return "排除", "今日板数缺失或不连续", {}
        return "晋级", None, up
    if failed:
        return "断板", None, failed
    if not follow or follow["change_pct"] is None:
        return "排除", "缺少当日有效表现", {}
    if (follow["amount"] or 0) <= 0:
        return "排除", "无有效成交额", {}
    # 东财六池校验总数并整体替换。人工导入可能只有子集，不能凭缺榜判定上涨股断板。
    if follow["change_pct"] > 0 and follow["provider"] != "eastmoney":
        return "排除", "上涨但缺少封板状态证据", {}
    return "断板", None, follow


def promotions(previous: list[dict], current: list[dict]) -> list[dict]:
    """按昨日板数固定分母候选。收益与晋级各自计数，零分母返回空值。"""
    by_symbol = defaultdict(dict)
    for row in current:
        by_symbol[row["security_id"]].setdefault(row["pool"], row)
    groups = defaultdict(list)
    seen = set()
    for row in previous:
        symbol = row["security_id"]
        if row["pool"] != "涨停" or symbol in seen:
            continue
        seen.add(symbol)
        level = row["streak"]
        if not level or level < 1:
            level = 0
            status, reason, evidence = "排除", "昨日板数缺失", {}
        else:
            status, reason, evidence = _status(level, by_symbol[symbol])
        groups[level].append(
            {
                "symbol": symbol,
                "status": status,
                "reason": reason,
                "change_pct": evidence.get("change_pct"),
                "source": row["provider"],
                "evidence": evidence.get("pool"),
                "provider": evidence.get("provider"),
            }
        )

    result = []
    for level, members in sorted(groups.items(), reverse=True):
        advanced = sum(m["status"] == "晋级" for m in members)
        broken = sum(m["status"] == "断板" for m in members)
        valid = advanced + broken
        changes = [m["change_pct"] for m in members if m["change_pct"] is not None]
        result.append(
            {
                "level": level,
                "members": members,
                "valid": valid,
                "advanced": advanced,
                "broken": broken,
                "excluded": len(members) - valid,
                "rate": advanced / valid if valid else None,
                "samples": len(changes),
                "average": mean(changes) if changes else None,
                "median": median(changes) if changes else None,
                "positive": sum(x > 0 for x in changes) / len(changes)
                if changes
                else None,
            }
        )
    return result
