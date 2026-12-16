"""Native 旧导入路径。共享实现见 nexus_context.providers。"""
from nexus_context.providers import (
    GROUP_TIMEOUT,
    ProviderRegistration,
    ContextProviderRegistry,
)

__all__ = ['GROUP_TIMEOUT', 'ProviderRegistration', 'ContextProviderRegistry']
