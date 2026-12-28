"""个人原文库。索引不授予下载权限，按篇确认后仅对应证券可查阅原文及页内证据。"""

import hashlib
import http.client
import json
import re
from datetime import date, datetime

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from ..market.windows import ZONE
from ..service import audit
from ..watchlist import _latest_dataset_rows, _lock_symbol
from . import locations, pdf_io, sources

HOSTS = {
    "cninfo": "static.cninfo.com.cn",
    "eastmoney": "pdf.dfcfw.com",
    "hkex": "www1.hkexnews.hk",
}


def candidates(db, symbol: str) -> list[dict]:
    """服务端重建候选，令牌绑定证券、来源、地址和元数据，拒绝客户端 URL。"""
    result = {}
    for dataset, provider in (
        ("文件", "cninfo"),
        ("文件", "hkex"),
        ("事件索引", "cninfo"),
        ("调研", "cninfo"),
        ("研报预测", "eastmoney"),
    ):
        if provider == "hkex" and not symbol.startswith("HK."):
            continue
        if not sources.allowed(db, provider):
            continue
        for row in _latest_dataset_rows(db, symbol, dataset, 100):
            if (
                row["provider"] != ("csv" if provider == "hkex" else provider)
                or row["business_date"] > datetime.now(ZONE).date()
            ):
                continue
            body = row["body"]
            doc = str(body.get("document_id") or body.get("report_id") or "")
            if not doc:
                continue
            if provider == "eastmoney":
                if not re.fullmatch(r"[A-Za-z0-9]+", doc) or not body.get(
                    "published_at"
                ):
                    continue
                url = f"https://pdf.dfcfw.com/pdf/H3_{doc}_1.pdf"
            else:
                url = body.get("attachment_url") or body.get("url")
            try:
                host, _ = pdf_io.target(url)
            except ValueError:
                continue
            if host != HOSTS[provider]:
                continue
            metadata = {
                k: body.get(k)
                for k in (
                    "institution",
                    "analyst",
                    "rating",
                    "license",
                    "publisher",
                    "eps",
                    "target",
                    "fiscal_year",
                    "category",
                    "published_at",
                    "replaces_id",
                )
            }
            metadata.update(title=body.get("title") or doc, url=url, dataset=dataset)
            item = {
                "symbol": symbol,
                "provider": provider,
                "source_id": doc,
                "published": str(row["business_date"]),
                "metadata": metadata,
            }
            item["token"] = hashlib.sha256(
                json.dumps(item, sort_keys=True).encode()
            ).hexdigest()
            result.setdefault((provider, doc), item)
    return sorted(result.values(), key=lambda r: r["published"], reverse=True)


def _content_lock(db, digest: str):
    # 共享原件的最后一次撤权和其他证券的首次引用必须串行。
    db.execute("SELECT pg_advisory_xact_lock(7316,hashtext(%s))", (digest,))


def _index(db, digest: str, data: bytes):
    _content_lock(db, digest)
    # 无可引用文本的待处理原件允许重试，已有证据块永不原地改写。
    if db.execute(
        "SELECT 1 FROM pdf_object WHERE digest=%s AND status <> 'pending'", (digest,)
    ).fetchone():
        return
    pages = pdf_io.parse(data)
    status = "pending" if not any(pages) else "ready" if all(pages) else "partial"
    db.execute(
        """INSERT INTO pdf_object(digest,payload,pages,status) VALUES(%s,%s,%s,%s)
        ON CONFLICT(digest) DO UPDATE SET pages=excluded.pages,status=excluded.status""",
        (digest, data, len(pages) or None, status),
    )
    # 每块至多 800 个字符，保留 80 字重叠，页码和块序号从 1 开始。
    with db.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO pdf_passage VALUES(%s,%s,%s,%s)",
            (
                (digest, n, i + 1, text[pos : pos + 800])
                for n, text in enumerate(pages, 1)
                for i, pos in enumerate(range(0, max(1, len(text) - 80), 720))
                if text
            ),
        )


def collect(db, symbol: str, token: str) -> dict:
    """一次请求仅授权一篇，重复内容和元数据均相同时复用当前版本。"""
    _lock_symbol(db, symbol)
    item = next((r for r in candidates(db, symbol) if r["token"] == token), None)
    if not item:
        raise HTTPException(409, "document_changed")
    try:
        data = pdf_io.download(item["metadata"]["url"])
    except (ValueError, OSError, http.client.HTTPException) as exc:
        raise HTTPException(502, "document_unavailable") from exc
    digest = hashlib.sha256(data).hexdigest()
    _index(db, digest, data)
    key = (symbol, item["provider"], item["source_id"])
    last = db.execute(
        """SELECT id,digest,metadata,published FROM pdf_version
        WHERE symbol=%s AND provider=%s AND source_id=%s ORDER BY id DESC LIMIT 1""",
        key,
    ).fetchone()
    audit(db, "document_collect")
    if (
        last
        and last["digest"] == digest
        and last["metadata"] == item["metadata"]
        and str(last["published"]) == item["published"]
    ):
        return {"id": last["id"], "reused": True}
    row = db.execute(
        """INSERT INTO pdf_version(symbol,provider,source_id,digest,published,metadata)
        VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
        (*key, digest, item["published"], Jsonb(item["metadata"])),
    ).fetchone()
    return {"id": row["id"], "reused": False}


def revoke(db, symbol: str, version: int | None = None) -> None:
    """按索引撤销全部版本，永久清理自选时清除该证券所有授权。"""
    _lock_symbol(db, symbol)
    if version is None:
        rows = db.execute(
            "DELETE FROM pdf_version WHERE symbol=%s RETURNING digest", (symbol,)
        )
    else:
        rows = db.execute(
            """DELETE FROM pdf_version WHERE symbol=%s AND (provider,source_id) IN
            (SELECT provider,source_id FROM pdf_version WHERE symbol=%s AND id=%s)
            RETURNING digest""",
            (symbol, symbol, version),
        )
    for digest in sorted({r["digest"] for r in rows}):
        _content_lock(db, digest)
        db.execute(
            """DELETE FROM pdf_object WHERE digest=%s AND NOT EXISTS
            (SELECT FROM pdf_version WHERE digest=%s)""",
            (digest, digest),
        )
    audit(db, "document_revoke")


def versions(db, symbol: str) -> list[dict]:
    """停用来源仍可撤权，不展示原文或片段。"""
    rows = db.execute(
        """SELECT v.*,o.status,o.pages FROM pdf_version v JOIN pdf_object o USING(digest)
        WHERE symbol=%s ORDER BY v.id DESC""",
        (symbol,),
    ).fetchall()
    enabled = {p: sources.allowed(db, p) for p in {r["provider"] for r in rows}}
    for r in rows:
        r["enabled"] = enabled[r["provider"]]
    return rows


def original(db, symbol: str, version: int) -> bytes:
    """只按授权版本读取，不允许按共享摘要直接访问。"""
    row = db.execute(
        """SELECT provider,payload FROM pdf_version JOIN pdf_object USING(digest)
        WHERE symbol=%s AND id=%s""",
        (symbol, version),
    ).fetchone()
    if not row or not sources.allowed(db, row["provider"]):
        raise HTTPException(404, "document_unavailable")
    return bytes(row["payload"])


def search(
    db, symbol: str, as_of: date, query: str, version: int | None = None
) -> dict:
    """先限定版本再按字面量检索。正反关键词是阅读线索，不代表对公司作出判断。"""
    if not query.strip() or "\x00" in query or as_of > datetime.now(ZONE).date():
        raise HTTPException(422, "invalid_input")
    allowed = [p for p in HOSTS if sources.allowed(db, p)]
    # 引用还原同样受证券、指定版本、来源及发布日期限制，不回退到其他版本。
    ref = re.fullmatch(
        r"\[ID:([1-9]\d{0,17})\.([1-9]\d{0,3})\.([1-9]\d{0,5})\]", query.strip()
    )
    page = part = None
    if ref:
        ref_version, page, part = map(int, ref.groups())
        if version and version != ref_version:
            return {"positive": [], "risk": [], "match": []}
        version = ref_version
        query = ""
    rows = db.execute(
        """WITH visible AS MATERIALIZED (
        SELECT DISTINCT ON (provider,source_id) id,digest,published,metadata,provider
        FROM pdf_version WHERE symbol=%s AND provider=ANY(%s) AND published<=%s
          AND (%s::bigint IS NULL OR id=%s)
        ORDER BY provider,source_id,id DESC
    ), matches AS (
        SELECT v.id,v.published,v.metadata->>'title' AS title,v.provider,p.page_no,p.part,p.passage,
               signals.side
        FROM visible v JOIN pdf_passage p USING(digest)
        CROSS JOIN LATERAL (VALUES
            ('positive',p.passage ~ '(增长|改善|扭亏|上调|买入|增持|盈利提升)'),
            ('risk',p.passage ~ '(风险|下滑|下降|亏损|减值|下调|减持|不确定)'),
            ('match',true)) signals(side,hit)
        WHERE signals.hit AND (%s::int IS NULL OR (p.page_no=%s AND p.part=%s)) AND strpos(lower(p.passage),lower(%s))>0
    ), ranked AS (
        SELECT *,row_number() OVER(PARTITION BY side ORDER BY published DESC,id DESC,page_no,part) AS rank FROM matches
    ) SELECT * FROM ranked WHERE rank<=10 ORDER BY side,rank""",
        (symbol, allowed, as_of, version, version, page, page, part, query.strip()),
    )
    rows = rows.fetchall()
    locations.annotate(db, symbol, rows, query.strip())
    groups = {"positive": [], "risk": [], "match": []}
    for row in rows:
        row["citation"] = f"[ID:{row['id']}.{row['page_no']}.{row['part']}]"
        groups[row["side"]].append(row)
    return groups


def interactions(db, symbol: str, as_of: date) -> list[dict]:
    """读取最近 200 条本地问题。回答按来源时间裁剪，不将原始提问者身份交给客户端。"""
    market = symbol.split(".")[0]
    if market not in ("SH", "SZ"):
        return []
    if as_of > datetime.now(ZONE).date():
        raise HTTPException(422, "future_date")
    sh = market == "SH"
    dataset = "沪市互动问答" if sh else "深市互动问答"
    allowed = {}
    items = []
    for row in _latest_dataset_rows(db, symbol, dataset, 200, as_of=as_of):
        provider = row["provider"]
        if provider not in allowed:
            allowed[provider] = sources.allowed(db, provider, dataset)
        body = row["body"]
        if not allowed[provider] or not body.get("question"):
            continue
        stamp = body.get("replied_time" if sh else "updated_time")
        answer = body.get("reply" if sh else "answer")
        try:
            t = datetime.fromisoformat(str(stamp).strip().replace("/", "-"))
            if t.tzinfo:
                t = t.astimezone(ZONE)
            visible = row["business_date"] <= t.date() <= as_of
        except (ValueError, OverflowError):
            visible = False
        items.append(
            {
                "id": row["id"],
                "provider": provider,
                "asked": row["business_date"],
                "question": body["question"],
                "answer": answer if visible else None,
                "stamp": stamp if visible else None,
                "fetched_at": row["fetched_at"],
            }
        )
    return items
