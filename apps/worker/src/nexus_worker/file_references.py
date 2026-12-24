"""当前 Run 的授权文件引用。

- 跨会话/不可变产物引用（``/references/<artifact_id>``）仅通过 ``read_file`` 按冻结摘要只读分页读取，不投射到可写目录。
- 本人工作空间文件引用（``/workspace/<path>``）在模型调用前校验成员归属与文件存在性；运行期间交由沙箱原生 ``/workspace`` 读写，
  不锁定初始修订号，确保「让 AI 修改」先编辑再复查的闭环不被自锁。
"""
from hashlib import sha256
from uuid import UUID

from nexus_core.sandbox import FileChunk, SandboxError
from nexus_platform.artifacts import service
from nexus_platform.errors import PlatformError
from nexus_platform.identity.service import require_membership, resolve_user
from nexus_sandbox.files import MAX_READ_BYTES
from nexus_sandbox.workspace_browser import WorkspaceBrowser


class ReferenceReader:
    """工具网关完成工具授权后，对跨会话产物引用再校验资源权限和冻结内容摘要。"""

    def __init__(self, factory, context, root):
        self.factory = factory
        self.context = context
        self.browser = WorkspaceBrowser(root, quota_bytes=0)
        self.refs = {ref["virtual"]: ref for ref in context.file_refs}

    def check(self):
        """运行启动前校验本人身份、工作区文件存在性与产物读取权限。"""
        ctx = self.context
        with self.factory() as db:
            user = resolve_user(db, ctx.principal)
            require_membership(db, ctx.tenant_id, user.id)
            if user.id != ctx.principal_id:
                raise SandboxError("workspace_readonly")
            for ref in self.refs.values():
                if ref.get("path"):
                    self.browser.inspect(ref["path"])
                else:
                    service.get_artifact(db, ctx.principal, ctx.tenant_id, UUID(ref["artifact_id"]))

    def read(self, path: str, start: int, limit: int) -> FileChunk | None:
        """本人 /workspace/... 路径交回原沙箱实时读写；仅 /references/<artifact_id> 走冻结只读读取。"""
        ref = self.refs.get(path)
        if not ref or ref.get("path"):
            return None
        ctx = self.context
        try:
            with self.factory() as db:
                _, stored = service.open_artifact(db, ctx.principal, ctx.tenant_id, UUID(ref["artifact_id"]))
                with stored.open("rb") as stream:
                    data = stream.read(MAX_READ_BYTES + 1)
        except (PlatformError, OSError) as exc:
            raise SandboxError("workspace_not_found") from exc
        if len(data) > MAX_READ_BYTES:
            raise SandboxError("sandbox_file_too_large")
        if sha256(data).hexdigest() != ref["revision"]:
            raise SandboxError("workspace_file_conflict")
        if b"\0" in data[:8192]:
            raise SandboxError("sandbox_binary_file")
        lines = data.decode("utf-8", "replace").splitlines()
        end = start - 1 + limit
        return FileChunk(
            "\n".join(lines[start - 1:end]),
            start,
            len(lines),
            end + 1 if end < len(lines) else None,
            len(data),
        )
