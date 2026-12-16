"""合并已授权的会话、Run 与插件上下文，不读取数据库或调用供应商。"""
from dataclasses import replace

from nexus_core.runtime import ContextBlock, RunContextSnapshot, RuntimeFault
from nexus_core.runtime.context import context_digest
from nexus_core.runtime.context_assembly import RequestContextAssembler


def extend_snapshot(base: RunContextSnapshot, blocks: tuple[ContextBlock, ...]) -> RunContextSnapshot:
    """按既有 Worker 顺序追加插件贡献，保留基础来源与历史位置，不重复执行提供者。

    空贡献复用不可变快照。键冲突或基础快照缺失系统前缀时拒绝生成歧义输入。
    """
    if not blocks:
        return base
    if (not base.messages or base.messages[0].role != "system"
            or {b.key for b in base.blocks}.intersection(b.key for b in blocks)):
        raise RuntimeFault("context_configuration_invalid")
    plugin = RequestContextAssembler().assemble(blocks, ())
    system = replace(base.messages[0], content=base.messages[0].content + plugin.messages[0].content)
    # 与 DurableRuntimeStore.save_context_blocks 的持久化标识使用相同排序和输入。
    digests = tuple(sorted(base.manifest.block_digests + plugin.manifest.block_digests))
    manifest = replace(
        base.manifest,
        assembly_id=context_digest({"blocks": digests, "tools": base.manifest.tools_digest}),
        block_digests=digests,
        dependencies=tuple(dict.fromkeys((*base.manifest.dependencies, *plugin.manifest.dependencies))),
    )
    return RunContextSnapshot(
        base.blocks + plugin.blocks, (system, *base.messages[1:], *plugin.messages[1:]), manifest,
    )
