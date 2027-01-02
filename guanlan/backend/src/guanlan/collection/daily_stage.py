"""历史日线按自然年暂存，证券小组只控制事务大小，不改变单股年度文件布局。"""

import json
from collections import defaultdict
from contextlib import ExitStack
from tempfile import SpooledTemporaryFile

from . import reliability
from .write_lease import renew_while_writing

GROUP_SIZE = 40
BUFFER_BYTES = 256 * 1024


class AnnualStage(ExitStack):
    """每个市场分组单独顺序追加，退出时释放所有临时文件。单次请求的结果直接保存在内存中。"""

    def __init__(self, root, members, *, single):
        super().__init__()
        self.root = root
        self.single = single
        self.groups = {}
        self.accepted = defaultdict(int)
        self.buffers = {}
        counts = defaultdict(int)
        for symbol in sorted(members):
            market = symbol[:2]
            self.groups[symbol] = market, counts[market] // GROUP_SIZE
            counts[market] += 1

    def append(self, rows, bit):
        """追加一个已经归一化的交易日，仅在暂存超过每组预算时写入匿名临时文件。"""
        by_group = defaultdict(list)
        for row in rows:
            symbol = row["s"]
            self.accepted[symbol] |= bit
            by_group[self.groups[symbol]].append(row)
        for group, records in by_group.items():
            if self.single:
                self.buffers.setdefault(group, []).extend(records)
                continue
            if group not in self.buffers:
                self.root.mkdir(parents=True, exist_ok=True)
                self.buffers[group] = self.enter_context(
                    SpooledTemporaryFile(max_size=BUFFER_BYTES, dir=self.root)  # noqa: SIM115 - ExitStack
                )
            block = json.dumps(records, separators=(",", ":"), allow_nan=False).encode()
            self.buffers[group].write(block + b"\n")

    def batches(self):
        """逐组读回一年的实收，数值字段沿用归一化后的十进制字符串。"""
        for group in sorted(self.buffers):
            buf = self.buffers.pop(group)
            if self.single:
                yield group[0], buf
            else:
                buf.seek(0)
                records = [row for block in buf for row in json.loads(block)]
                buf.close()
                yield group[0], records


def publish(
    cfg, task, progress, stage, changes, guard, store_daily, provider, needs, received
):
    """提交一次区间请求或一个截面年度批次。每个分片的文件清单、水位及日志原子提交，取消时丢弃尚未提交的部分。"""
    if not stage.accepted:
        return
    tracker = task["dataset_tracker"]
    row = tracker.row
    row.update(batch_done=0, batch_size=len(stage.accepted))
    tracker.writing = True
    tracker.next_update = 0
    try:
        with cfg.db() as db:
            guard(db, task, progress)
        with renew_while_writing(cfg, task) as committed:
            for market, records in stage.batches():
                if not reliability.has_space(cfg):
                    reliability.stop_for_space(cfg, task)
                    return
                counts = {}
                symbols = {r["s"] for r in records}

                def check(db, symbols=symbols, counts=counts, records=records):
                    # 与清单在同一事务发布，跨年仍有缺口的证券暂不计入。
                    if "daily_filled" in row:
                        row["daily_filled"] += sum(
                            needs[s] == stage.accepted[s] for s in symbols
                        )
                    row["batch_done"] += len(symbols)
                    row["batch_written"] = row.get("batch_written", 0) + sum(
                        counts.values()
                    )
                    tracker.log(
                        "批量更新成功",
                        provider,
                        received=len(records),
                        written=sum(counts.values()),
                    )
                    tracker.next_update = 0
                    guard(db, task, progress)

                with cfg.db() as db:
                    db.guard_publication(check)
                    store_daily(db, task, market, provider, records, changes=counts)
                for symbol in symbols:
                    mask = stage.accepted[symbol]
                    needs[symbol] &= ~mask
                    received[symbol] += mask.bit_count()
                changes.update(counts)
                committed()
    finally:
        tracker.writing = False
        row.pop("batch_done", None)
