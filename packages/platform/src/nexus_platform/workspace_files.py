"""工作区偏好和产物副本索引。文件可用性始终由调用方实时校验。"""
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus_core.platform import utc_now
from nexus_platform.persistence.models.artifact import WorkspaceFileRecord as Record


def key(path: str) -> str:
    """固定长度的主键避免长多字节路径超过索引限制。"""
    return sha256(path.encode()).hexdigest()


def lookup(db: Session, tenant: UUID, user: UUID, path: str) -> Record | None:
    """只查询指定空间、本人路径。"""
    return db.get(Record, (tenant, user, key(path)))


def track(db: Session, tenant: UUID, user: UUID, path: str, *, favorite: bool | None = None,
          artifact: UUID | None = None, revision: str = "", source: str = "") -> None:
    """记录访问或收藏，移动时保留原收藏及独立副本来源。"""
    row = lookup(db, tenant, user, path)
    if row is None:
        row = Record(tenant_id=tenant, user_id=user, path_key=key(path), path=path)
        db.add(row)
    if revision:
        row.artifact_id, row.revision, row.favorite = artifact, revision, False
    if source and (original := lookup(db, tenant, user, source)):
        row.favorite = original.favorite
        if original.revision == revision:
            row.artifact_id = original.artifact_id
        db.delete(original)
    if favorite is not None:
        row.favorite = favorite
    row.visited = utc_now()


def entries(db: Session, tenant: UUID, user: UUID, category: str):
    """按最近访问时间读取个人索引，不返回其他用户记录。"""
    query = select(Record).where(Record.tenant_id == tenant, Record.user_id == user)
    if category == "favorites":
        query = query.where(Record.favorite.is_(True))
    if category == "saved":
        query = query.where(Record.artifact_id.is_not(None))
    return db.scalars(query.order_by(Record.visited.desc(), Record.path_key))
