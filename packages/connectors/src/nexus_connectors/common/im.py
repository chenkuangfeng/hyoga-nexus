"""平台无关的文字私聊消息；不携带 Nexus 数据库或 SDK 对象。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class TextMessage:
    """经平台验证的私聊消息；context 仅用于回复，不进入模型上下文。"""
    id: str
    sender: str
    conversation: str
    text: str
    context: str = ''
    files: tuple[dict, ...] = ()


class DeliveryError(Exception):
    """安全的投递错误码；retry 仅表示平台明确拒绝且允许重试。"""
    def __init__(self, code: str, *, retry: bool = False):
        super().__init__(code)
        self.retry = retry
