"""席位资料读写。兼容原标注接口，按代码和有效期关联，不修改交易事实。"""

import re
from datetime import date

from psycopg import Connection


def save_profile(
    db: Connection,
    code: str,
    since: date,
    until_day: date,
    label: str,
    evidence: str,
    confidence: int,
) -> None:
    """保存已校验的标注。无明确前缀时类型留空，不推断身份或写入研究结果。"""
    match = re.fullmatch(
        r"(机构|游资|外资|陆股通|量化|券商自营)[：:](?=\s*\S)(.+)", label, re.DOTALL
    )
    kind, name = match.groups() if match else (None, label)
    db.execute(
        """INSERT INTO dragon_seat_profile
           (code,since,until_day,seat_type,seat_name,evidence,confidence)
           VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(code,since) DO UPDATE SET
           until_day=excluded.until_day,seat_type=excluded.seat_type,
           seat_name=excluded.seat_name,evidence=excluded.evidence,
           automatic=false,directory_day=NULL,confidence=excluded.confidence,updated_at=clock_timestamp()""",
        (code, since, until_day, kind, name, evidence, confidence),
    )


def profile_labels(db: Connection, start: date, end: date) -> list[dict]:
    """返回与窗口相交的标注，先人工后自动，同类新起始日优先。兼容标签只在读取时组合。"""
    return db.execute(
        """SELECT code,since,until_day,evidence,confidence,updated_at,automatic,directory_day,
                  concat_ws('：',seat_type,seat_name) AS label
           FROM dragon_seat_profile
           WHERE since<=%s AND until_day>=%s ORDER BY automatic,since DESC""",
        (end, start),
    ).fetchall()
