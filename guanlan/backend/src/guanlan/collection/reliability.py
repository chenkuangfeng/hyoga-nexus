"""单任务内的请求退避和采集资源保护。"""

import shutil
from collections import defaultdict
from time import monotonic, sleep


class Backoff:
    """按供应商和数据集分别计数。网络故障连续三次后暂停一分钟，再允许单线程试探。"""

    def __init__(self):
        self.failures = defaultdict(int)
        self.until = {}
        self.waited = set()
        self.rejected = set()
        self.daily_backup = {}

    def wait_once(self, source, dataset, heartbeat):
        """最后候选只等待一次恢复。等待中每五秒复核任务，异常交由调用方处理。"""
        key = source, dataset
        if key in self.waited or not self.blocked(source, dataset):
            return
        self.waited.add(key)
        while (remaining := self.until[key] - monotonic()) > 0:
            sleep(min(5, remaining))
            heartbeat()

    def blocked(self, source, dataset):
        return self.until.get((source, dataset), 0) > monotonic()

    def daily_order(self, market, choices):
        """历史日线主源反复探测失败时，优先使用本市场已成功的备用源。

        首次熔断仍为 60 秒。后续延迟只调整尝试顺序，不延长硬冷却，
        备用失败后可立即回到已过冷却的主源，且不会跳过来源授权。
        """
        if len(choices) < 2:
            return choices
        key = choices[0], "日线"
        backup = self.daily_backup.get(market)
        failures = self.failures.get(key, 0)
        if failures < 4 or backup not in choices[1:]:
            return choices
        delay = min(300, 60 * 2 ** min(3, failures - 3))
        now = monotonic()
        until = self.until[key]
        if until <= now < until + delay - 60:
            return [backup, *(s for s in choices if s != backup)]
        return choices

    def rate(self, source, dataset, configured):
        return max(1, configured // (2 ** min(3, self.failures[source, dataset])))

    def record(self, source, dataset, error):
        key = source, dataset
        if error == "network_error":
            self.failures[key] += 1
            if self.failures[key] >= 3:
                self.until[key] = monotonic() + 60
        elif error not in ("rate_limited", "circuit_open", "source_disabled"):
            self.failures.pop(key, None)
            self.until.pop(key, None)


def has_space(cfg):
    """目录首次创建前检查最近的父文件系统，零门限关闭检查。"""
    path = cfg.warehouse_dir.resolve()
    while not path.exists() and path.parent != path:
        path = path.parent
    return shutil.disk_usage(path).free >= cfg.min_free_mb * 1024**2


def compact(db, days):
    """清除过期采集明细。外键、幂等键及最近失败任务的最小重试范围独立保留。"""
    if not days:
        return
    # 研究计划按 slot 判断是否已执行，清除文字明细但保留调度标记。
    db.execute(
        """UPDATE dragon_run SET detail='' WHERE detail<>''
           AND updated_at < now()-make_interval(days=>%s)""",
        (days,),
    )
    db.execute(
        """WITH old AS (
           SELECT id FROM job j WHERE kind='collection'
           AND (result IS NOT NULL OR dataset_progress IS NOT NULL OR error IS NOT NULL
                OR (payload ? 'retry_targets' AND EXISTS (
                    SELECT FROM job n WHERE n.schedule_code=j.schedule_code AND n.id>j.id)))
           AND state IN ('succeeded','partial','failed','cancelled')
           AND finished_at < now() - make_interval(days=>%s)
           AND NOT EXISTS (SELECT FROM job child WHERE child.state IN ('queued','running')
                           AND child.payload->>'directory_job'=j.id::text)
           ORDER BY id LIMIT 10 FOR UPDATE SKIP LOCKED)
           UPDATE job j SET result=NULL, dataset_progress=NULL, error=NULL,
           payload=CASE WHEN state IN ('partial','failed') AND schedule_code IS NOT NULL
               AND NOT EXISTS (SELECT FROM job n WHERE n.schedule_code=j.schedule_code AND n.id>j.id)
               THEN payload || jsonb_strip_nulls(jsonb_build_object('retry_targets',(
                   SELECT jsonb_agg(jsonb_build_object('dataset',i->'dataset','market',i->'market',
                       'symbol',i->'symbol','phase',i->'phase','members',i->'members',
                       'failed',i->'failed','requested_symbols',i->'requested_symbols','error',true))
                   FROM jsonb_array_elements(result) i WHERE i->>'error' IS NOT NULL)))
               ELSE payload - 'retry_targets' END
           WHERE id IN (SELECT id FROM old)""",
        (days,),
    )


def stop_for_space(cfg, task):
    """只终止当前有效租约，已经提交的批次由下次按实收恢复。"""
    with cfg.db() as db:
        db.execute(
            """UPDATE job SET state='failed', error='capacity', finished_at=now(),lease_until=NULL
            WHERE id=%s AND generation=%s AND state='running' AND lease_until>clock_timestamp()""",
            (task["id"], task["generation"]),
        )
