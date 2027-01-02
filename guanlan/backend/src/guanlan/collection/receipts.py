"""采集事务账本。仅保存归一化业务字段的摘要，不存请求头或供应商响应。"""

import hashlib
import json

from .catalog import SCHEMA


def record(db, job, dataset, market, provider, rows):
    """同一任务的同内容重放只记一次，首末日期为实收边界，不推断区间连续。"""
    if not rows:
        return
    allowed = set(SCHEMA[dataset]["fields"]) | {
        "filing_date",
        "published_at",
        "disclosure_date",
        "announce_date",
        "ann_date",
        "adjust",
    }
    dates = []
    fields = set()
    hashes = []
    for item in rows:
        row = {k: v for k, v in item["b"].items() if k in allowed and v is not None}
        fields.update(row)
        dates.append(str(item["d"]))
        hashes.append(
            hashlib.sha256(
                json.dumps(
                    [item["s"], item["d"], item.get("k"), row],
                    sort_keys=True,
                    default=str,
                ).encode()
            ).digest()
        )
    if provider == "tencent_web":
        provider = "tencent"
    digest = hashlib.sha256(b"".join(sorted(hashes))).hexdigest()
    db.execute(
        """INSERT INTO input_receipt(job_id,dataset,market,provider,first_day,last_day,records,fields,digest)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            job,
            dataset,
            market,
            provider,
            min(dates),
            max(dates),
            len(rows),
            sorted(fields),
            digest,
        ),
    )
