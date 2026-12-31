"""按已冻结的执行项增量汇总，不在心跳中扫描逐股结果。"""

from time import monotonic


class DatasetProgress:
    """每个领取代次独立计数。执行项可以是证券、市场或来源批次。"""

    def __init__(
        self, parts: list, history_index: int, recurring: bool, daily: set[str]
    ):
        self.checkpoint = 0
        self.rows = {}
        self.keys = []
        self.item = None
        self.next_update = 0.0
        for i, (dataset, _, _, symbol) in enumerate(parts):
            phase = None
            if recurring:
                phase = (
                    "current" if i < history_index and dataset in daily else "history"
                )
            key = (dataset, phase)
            self.keys.append(key)
            row = self.rows.setdefault(
                key,
                {
                    "dataset": dataset,
                    "phase": phase,
                    "total": 0,
                    "success": 0,
                    "skipped": 0,
                    "failed": 0,
                    "seconds": 0.0,
                    "issues": {},
                    "unit": "只" if symbol else "批",
                },
            )
            row["total"] += 1

    def begin(self, index: int, item: dict) -> None:
        """切换时结算上一项，覆盖主循环中提前 continue 的路径。"""
        self.finish()
        self.index = index
        self.row = self.rows[self.keys[index]]
        self.item = item
        self.started = monotonic()

    def finish(self) -> None:
        """最终错误优先于跳过，换源成功只计一次成功。"""
        if self.item is None:
            return
        item, row = self.item, self.row
        self.item = None
        row["seconds"] += monotonic() - self.started
        status = (
            "failed"
            if item.get("error")
            else "skipped"
            if item.get("skipped")
            else "success"
        )
        # 只跨过连续完成的单元，失败或中断后依靠实收再查缺。
        if status != "failed" and self.index == self.checkpoint:
            self.checkpoint += 1
        row[status] += 1
        if status == "skipped" and item["skipped"] in ("suspended", "delisted", "not_listed"):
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

    def snapshot(self, vendor: str | None) -> list | None:
        """首次和收尾强制发布，运行中最多每两秒随心跳发布一次。"""
        now = monotonic()
        if self.item is not None and now < self.next_update:
            return None
        self.next_update = now + 2
        result = []
        for row in self.rows.values():
            data = {**row, "issues": list(row["issues"].values())}
            if self.item is not None and self.row is row:
                data.update(current=self.item["symbol"], provider=vendor)
                data["seconds"] += now - self.started
            data["seconds"] = round(data["seconds"], 2)
            result.append(data)
        return result
