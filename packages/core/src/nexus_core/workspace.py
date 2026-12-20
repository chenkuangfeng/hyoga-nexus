"""工作区路径契约。调用方提供持久化名称，文件创建、授权和回收由各执行端负责。"""
from dataclasses import dataclass
from pathlib import Path


def segment(name: str) -> str:
    """校验一个跨平台路径段，非法名称拒绝拼接。"""
    if (not isinstance(name, str) or not name or len(name) > 120 or name.startswith('.')
            or name.endswith((' ', '.')) or any(c in '/\\:' or ord(c) < 32 or ord(c) == 127 for c in name)):
        raise ValueError('Invalid workspace segment')
    return name


def user_root(root: Path, tenant: str, user: str) -> Path:
    """返回指定空间内的用户根，不能直接挂载给工具。"""
    return root / 'tenants' / segment(tenant) / 'users' / segment(user)


@dataclass(frozen=True)
class WorkspaceLayout:
    """用户根下按资源类型组织目录，路径计算不依赖执行后端。"""
    root: Path
    tenant: str
    user: str

    def __post_init__(self) -> None:
        for value in (self.tenant, self.user):
            segment(value)

    @property
    def owner(self) -> Path:
        return user_root(self.root, self.tenant, self.user)

    def resource(self, kind: str) -> Path:
        """只接受固定业务资源类型。"""
        if kind not in ('sessions', 'home', 'data', 'skills'):
            raise ValueError('Invalid workspace resource')
        return self.owner / kind

    def session(self, name: str) -> Path:
        return self.resource('sessions') / segment(name)

    def skills(self, scope: str) -> Path:
        """系统、空间、个人技能分别按其来源持久化。"""
        if scope == 'system':
            return self.root / 'runtime' / 'skills'
        if scope == 'tenant':
            return self.root / 'tenants' / self.tenant / 'skills'
        if scope == 'private':
            return self.resource('skills')
        raise ValueError('Invalid skill scope')
