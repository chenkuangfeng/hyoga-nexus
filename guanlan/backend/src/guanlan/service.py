"""个人工作台服务。读快照和后台任务共用同一清单模型。"""

import hashlib
import secrets
from typing import Annotated, Literal

from psycopg import Connection
from pwdlib import PasswordHash
from pydantic import BaseModel, Field, StringConstraints


class Pool(BaseModel):
    """证券标识带市场，避免跨市场同码合并。仅做格式验证。"""

    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)
    ]
    mode: Literal["deep", "light"]
    symbols: list[
        Annotated[str, Field(pattern=r"^((SH|SZ|BJ)\.[0-9]{6}|HK\.[0-9]{5})$")]
    ] = Field(min_length=1, max_length=1000)


def audit(db: Connection, action: str) -> None:
    """只记录服务端操作名，不记录请求正文、密钥或会话。"""
    db.execute("INSERT INTO audit(action) VALUES(%s)", (action,))


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(db: Connection, scope: Literal["browser", "probe"]) -> str:
    """随机令牌仅签发时返回一次，库中仅保留摘要。"""
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM access_key WHERE expires<=now()")
    db.execute(
        "INSERT INTO access_key VALUES(%s,%s,now()+%s*interval '1 hour')",
        (digest(token), scope, 12 if scope == "browser" else 720),
    )
    audit(db, "issue_" + scope)
    return token


def authorized(db: Connection, token: str, scope: str) -> bool:
    return bool(
        token
        and db.execute(
            "SELECT 1 FROM access_key WHERE digest=%s AND scope=%s AND expires>now()",
            (digest(token), scope),
        ).fetchone()
    )


def login(db: Connection, password: str) -> str | None:
    """安装仅有一个所有者。登录失败也要提交审计记录。"""
    row = db.execute("SELECT password_hash FROM owner_account").fetchone()
    if not row or not PasswordHash.recommended().verify(password, row["password_hash"]):
        audit(db, "login_failed")
        return None
    return issue(db, "browser")


def capabilities() -> dict[str, object]:
    """REST 和 MCP 共享能力探针，不暴露持仓和私人清单。"""
    return {
        "service": "guanlan",
        "mode": "watchlist",
        "operations": [],
        "market_data": False,
    }


class TaskScope(BaseModel, extra="forbid"):
    """按任务指定自然年窗口；证券代码留空时由「我的自选」动态提供。"""

    symbols: list[
        Annotated[str, Field(pattern=r"^((SH|SZ|BJ)\.[0-9]{6}|HK\.[0-9]{5})$")]
    ] = Field(default_factory=list, max_length=10000)
    years: int = Field(strict=True, ge=1, le=10)


def daily_symbols(db: Connection) -> list[str]:
    """仅在行情计划授权腾讯日线时开放对应代码的图表；未显式填代码时自动读取「我的自选」。"""
    plan = (
        db.execute(
            "SELECT schedule_config FROM schedule_task WHERE code='prices' FOR SHARE"
        )
        .fetchone()["schedule_config"]
        .get("collection")
    )
    if plan and "日线" in plan["datasets"] and plan["source"] in ("auto", "tencent"):
        explicit = plan.get("symbols") or []
        if explicit:
            return explicit
        return [
            r["symbol"]
            for r in db.execute(
                "SELECT symbol FROM watchlist_item ORDER BY symbol"
            ).fetchall()
        ]
    return []
