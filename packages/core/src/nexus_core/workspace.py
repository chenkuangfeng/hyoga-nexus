"""工作区路径契约。调用方提供持久化名称，文件创建、授权和回收由各执行端负责。"""
from dataclasses import dataclass
from pathlib import Path


# 这些子树由独立授权入口映射，不能通过共享文件工具或远端工作区快照旁路访问；data 开放为用户与技能共享读写区。
MANAGED_DIRECTORIES = frozenset({"skills", "sessions", "home", "tmp"})

#: 工作区文件浏览器中整棵子树只读的运行状态与平台管理目录。
BROWSER_READ_ONLY_DIRECTORIES = frozenset({"sessions", "home", "skills"})

#: 平台接管的项目指令文件，普通文件接口只读，修改须走项目指令确认流程。
PROTECTED_INSTRUCTION_FILES = frozenset({"agents.md", "agents.override.md"})


def browser_readonly_path(parts: tuple[str, ...] | list[str]) -> bool:
    """True when a workspace-relative path is inside a read-only browser subtree."""
    return bool(parts and str(parts[0]).casefold().rstrip(" .") in BROWSER_READ_ONLY_DIRECTORIES)


def protected_instruction_file(name: str) -> bool:
    """True for AGENTS.md / AGENTS.override.md at any depth (case-insensitive)."""
    return name.casefold() in PROTECTED_INSTRUCTION_FILES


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

    @property
    def workspace(self) -> Path:
        """同一空间内用户共享的业务根，运行状态不进入此目录。"""
        return self.owner / "workspace"

    @property
    def codex_home(self) -> Path:
        """CLI 独占的用户状态，不作为业务目录挂载。"""
        return self.owner / "runtime" / ".codex"

    def drafts(self, session: str) -> Path:
        """会话授权的草稿视图。名称只在此视图内解析，不能指定其他会话。"""
        return self.resource("tmp") / "skills" / segment(session)

    def resource(self, kind: str) -> Path:
        """只接受固定业务资源类型。"""
        if kind not in ('sessions', 'home', 'data', 'skills', 'tmp', 'project'):
            raise ValueError('Invalid workspace resource')
        return self.workspace / kind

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
