"""按已冻结的执行项增量汇总，不在心跳中扫描逐股结果。"""

from datetime import datetime
from time import monotonic

from ..market.windows import ZONE


class DatasetProgress:
    """每个领取代次独立计数。执行项可以是证券、市场或来源批次。"""

    def __init__(self, parts: list):
        self.checkpoint = 0
        self.rows = {}
        self.keys = []
        self.offsets = []
        self.carried = set()
        self.daily_pending = set()
        self.pending = {}
        self.item = None
        self.next_update = 0.0
        for dataset, _, _, symbol in parts:
            key = (dataset, None)
            self.keys.append(key)
            row = self.rows.setdefault(
                key,
                {
                    "dataset": dataset,
                    "phase": None,
                    "total": 0,
                    "success": 0,
                    "skipped": 0,
                    "failed": 0,
                    "seconds": 0.0,
                    "written": 0,
                    "issues": {},
                    "unit": "只" if symbol else "批",
                },
            )
            self.offsets.append(row["total"])
            row["total"] += 1
            self.pending.setdefault(key, [])

    def log(self, action, provider=None, **details):
        """过程记录仅含结构化的业务字段，不保存请求体、URL、令牌或上游报错正文。"""
        if self.item is None:
            return
        history = self.row.setdefault("messages", [])
        history.append(
            dict(
                at=datetime.now(ZONE).isoformat(timespec="seconds"),
                action=action,
                provider=provider,
                **details,
            )
        )
        del history[:-10]

    def request(self, provider, params):
        """白名单过滤业务参数，限制多股代码长度。"""
        safe = {
            k: str(params[k])[:96]
            for k in (
                "symbol",
                "ts_code",
                "trade_date",
                "start_date",
                "end_date",
                "beg",
                "end",
                "exchange",
                "secid",
            )
            if params.get(k)
        }
        if not safe and self.item:
            safe["symbol"] = self.item["symbol"][:96]
        self.log("请求", provider, params=safe)

    def restore(self, rows):
        """按指标内部序号复用完成区间，执行形状变化时退回实收查缺。"""
        if not rows:
            return
        seeds = {(r["dataset"], r.get("phase")): r for r in rows}
        if seeds.keys() != self.rows.keys() or any(
            r["total"] != seeds[k]["total"] for k, r in self.rows.items()
        ):
            return
        positions = {}
        for key, row in self.rows.items():
            spans = seeds[key].get("completed_spans", [])
            positions[key] = {i for lo, hi in spans for i in range(lo, hi)}
            if positions[key]:
                row.update(
                    restored=len(positions[key]),
                    skipped=len(positions[key]),
                    skip_reasons={"resumed": len(positions[key])},
                    completed_spans=spans,
                )
        self.carried = {
            i for i, k in enumerate(self.keys) if self.offsets[i] in positions[k]
        }

    def _completed(self, row):
        """把本轮顺序提交的区间与续跑前已完成区间合并，失败位置留空。"""
        key = row["dataset"], row["phase"]
        spans = []
        for lo, hi in sorted(row.get("completed_spans", []) + self.pending[key]):
            if spans and lo <= spans[-1][1]:
                spans[-1][1] = max(hi, spans[-1][1])
            else:
                spans.append([lo, hi])
        return spans

    def begin(self, index: int, item: dict) -> None:
        """切换时结算上一项，覆盖主循环中提前 continue 的路径。"""
        self.finish()
        self.writing = False
        self.index = index
        self.row = self.rows[self.keys[index]]
        self.item = item
        self.started = monotonic()

    def finish(self) -> None:
        """最终错误优先于跳过，换源成功只计一次成功。"""
        if self.item is None:
            return
        item, row = self.item, self.row
        if item.get("error") or (item.get("attempts") and not item.get("skipped")):
            self.log(
                "更新失败" if item.get("error") else "处理完成",
                (item.get("attempts") or [{}])[-1].get("provider"),
                params={"symbol": item["symbol"][:96]},
                received=item.get("received", 0),
                written=item.get("written", 0),
            )
        self.item = None
        row["written"] += item.get("written") or 0
        for key in ("received", "inserted", "updated"):
            if key in item:
                row[key] = row.get(key, 0) + (item[key] or 0)
        row["seconds"] += monotonic() - self.started
        status = (
            "failed"
            if item.get("error")
            else "skipped"
            if item.get("skipped")
            else "success"
        )
        # 只跨过连续完成的单元，失败或中断后依靠实收再查缺。
        completed = status != "failed" and item.get("skipped") != "missing_daily"
        if completed and self.index == self.checkpoint:
            self.checkpoint += 1
        if completed:
            spans = self.pending[self.keys[self.index]]
            offset = self.offsets[self.index]
            if spans and spans[-1][1] == offset:
                spans[-1][1] += 1
            else:
                spans.append([offset, offset + 1])
        if "daily_covered" in row and item["symbol"] in self.daily_pending:
            self.daily_pending.remove(item["symbol"])
            if status == "success":
                row["daily_filled"] += 1
            elif status == "skipped":
                row["daily_covered"] += 1
        row[status] += 1
        if status == "skipped":
            reasons = row.setdefault("skip_reasons", {})
            reasons[item["skipped"]] = reasons.get(item["skipped"], 0) + 1
        if item.get("error") == "no_data":
            row["empty"] = row.get("empty", 0) + 1
        errors = [a for a in item["attempts"] if a.get("error")]
        if item.get("error") and (not errors or errors[-1]["error"] != item["error"]):
            errors.append({"error": item["error"]})
        if errors and status == "success":
            errors.append({"error": "recovered"})
        if item.get("retries"):
            errors.append({"error": "retry"})
        for attempt in errors:
            provider, reason = attempt.get("provider"), attempt["error"]
            key = (provider, reason)
            issue = row["issues"].setdefault(
                key, {"provider": provider, "reason": reason, "count": 0}
            )
            issue["count"] += item["retries"] if reason == "retry" else 1
            if row["unit"] == "只" and reason not in ("retry", "recovered"):
                # 同一股票可有多个独立窗口。保留失败区间，不保存上游响应或异常正文。
                detail = {"symbol": item["symbol"], "failed": status == "failed"}
                if attempt.get("start"):
                    detail.update(start=attempt["start"], end=attempt.get("end"))
                issue.setdefault("details", []).append(detail)

    def visible_progress(self, progress: int) -> int:
        """预检和批量写入期间按已确认的证券数展示进度，断点只由 finish 更新。"""
        daily = self.rows.get(("日线", None))
        if not daily or "daily_covered" not in daily:
            return progress
        done = sum(
            max(
                r["success"] + r["skipped"] + r["failed"],
                r.get("daily_covered", 0) + r.get("daily_filled", 0),
            )
            for r in self.rows.values()
        )
        return max(progress, min(95, 10 + done * 85 // len(self.keys)))

    def snapshot(self, vendor: str | None) -> list | None:
        """首次和收尾强制发布，运行中最多每两秒随心跳发布一次。"""
        now = monotonic()
        if self.item is not None and now < self.next_update:
            return None
        self.next_update = now + 2
        result = []
        for row in self.rows.values():
            data = {**row, "issues": list(row["issues"].values())}
            data["written"] += data.pop("batch_written", 0)
            data["completed_spans"] = self._completed(row)
            if self.item is not None and self.row is row:
                attempts = self.item.get("attempts", [])
                fallback = any(
                    a.get("error") and a.get("provider") != vendor for a in attempts
                )
                # 只上报实际经过的步骤，短步骤可能在两次心跳之间完成。
                retries = self.item.get("retries", 0)
                step = (
                    "write"
                    if self.writing
                    else "calculate"
                    if vendor == "local"
                    else "read"
                    if vendor == "csv"
                    else "fallback"
                    if vendor and fallback
                    else "retry"
                    if vendor and retries
                    else "fetch"
                    if vendor
                    else "check"
                )
                data.update(
                    current=self.item["symbol"],
                    provider=vendor,
                    step=step,
                    retries=retries,
                )
                data["seconds"] += now - self.started
            data["seconds"] = round(data["seconds"], 2)
            result.append(data)
        return result
