"""工作区路径契约。调用方提供持久化名称，文件创建、授权和回收由各执行端负责。"""
from dataclasses import dataclass
import os
from pathlib import Path


# 这些名称保留给用户级运行态（实际物理位于 runtime/ 下），禁止模型通过 /workspace 首段伪造或穿越遗留目录；data 开放为用户与技能共享读写区。
MANAGED_DIRECTORIES = frozenset({"skills", "sessions", "home", "tmp"})

#: 工作空间右侧栏默认隐藏的内部运行目录与系统缓存噪音（小写比对）。
HIDDEN_WORKSPACE_NAMES = frozenset({".jobs", ".ds_store", "__pycache__", *MANAGED_DIRECTORIES})

#: 历史兼容常量：运行态迁出后工作空间内不再保留平台只读子树。
BROWSER_READ_ONLY_DIRECTORIES: frozenset[str] = frozenset()

#: 模型工具侧受保护的项目指令文件（工作空间右侧栏面向所有者本人不锁定）。
PROTECTED_INSTRUCTION_FILES = frozenset({"agents.md", "agents.override.md"})


def browser_readonly_path(parts: tuple[str, ...] | list[str]) -> bool:
    """True when a workspace-relative path falls under a legacy managed runtime directory."""
    return bool(parts and str(parts[0]).casefold().rstrip(" .") in MANAGED_DIRECTORIES)


def hidden_workspace_entry(name: str, *, at_root: bool = False) -> bool:
    """判断工作空间文件树与搜索应忽略的内部噪音条目。"""
    key = name.casefold().rstrip(" .")
    if key in {".jobs", ".ds_store", "__pycache__"}:
        return True
    return at_root and key in MANAGED_DIRECTORIES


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
    """用户根下严格分离纯业务工作空间（workspace/）与内部运行态（runtime/）。"""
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
        """同一空间内用户共享的纯业务工作空间根，直接对应工作台右侧栏 `/`。"""
        return self.owner / "workspace"

    @property
    def runtime(self) -> Path:
        """同一空间内用户内部运行态根（HOME、临时目录、会话输出暂存与技能投射缓存）。"""
        return self.owner / "runtime"

    @property
    def codex_home(self) -> Path:
        """CLI 独占的用户状态，不作为业务目录挂载。"""
        return self.runtime / ".codex"

    @property
    def skill_drafts(self) -> Path:
        """用户级技能草稿目录，位于共享工作空间内，供 Native 与 Codex 跨会话共同编辑。"""
        return self.workspace / "skill-drafts"

    def drafts(self, session: str | None = None) -> Path:
        """返回用户级技能草稿根目录（不再按会话拆分，保留可选参数兼容旧调用方）。"""
        if session is not None:
            segment(session)
        return self.skill_drafts

    def resource(self, kind: str) -> Path:
        """按职责路由业务目录（workspace/）与运行态目录（runtime/）。"""
        if kind in ("data", "projects", "uploads", "skill-drafts"):
            return self.workspace / kind
        if kind in ("sessions", "home", "skills", "tmp"):
            return self.runtime / kind
        raise ValueError("Invalid workspace resource")

    def session(self, name: str) -> Path:
        return self.resource('sessions') / segment(name)

    def skills(self, scope: str) -> Path:
        """系统、空间、个人技能投射缓存分别按其来源持久化在运行态目录下。"""
        if scope == 'system':
            return self.root / 'runtime' / 'skills'
        if scope == 'tenant':
            return self.root / 'tenants' / self.tenant / 'skills'
        if scope == 'private':
            return self.resource('skills')
        raise ValueError('Invalid skill scope')

    def migrate_legacy(self) -> None:
        """在调用方持有用户租约时，安全迁移旧版遗留在 workspace/ 下的运行态目录与 project/。"""
        ws = self.workspace
        if not os.path.lexists(ws) or ws.is_symlink() or not ws.is_dir():
            return
        rt = self.runtime
        if os.path.lexists(rt) and rt.is_symlink():
            return
        for name in ("sessions", "home", "skills", "tmp"):
            old = ws / name
            target = rt / name
            if os.path.lexists(old) and not old.is_symlink() and old.is_dir() and not os.path.lexists(target):
                rt.mkdir(parents=True, exist_ok=True)
                try:
                    os.replace(old, target)
                except OSError:
                    pass
        old_project = ws / "project"
        new_projects = ws / "projects"
        if (os.path.lexists(old_project) and not old_project.is_symlink() and old_project.is_dir()
                and not os.path.lexists(new_projects)):
            try:
                os.replace(old_project, new_projects)
            except OSError:
                pass
