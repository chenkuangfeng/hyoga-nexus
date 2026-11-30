"""面向固定平台端点的有界 RFC 6455 客户端。

只提供本项目 JSON 网关需要的 TLS、文本/二进制帧、分片、控制帧和客户端掩码。
不协商压缩、代理或重定向；连接与写入均有超时，单消息最多 1 MiB。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import ssl
import struct
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

MAX_SIZE = 1024 * 1024


class Socket:
    """单读者连接；写入串行化，关闭由外层上下文负责。"""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer
        self.lock = asyncio.Lock()

    async def send(self, value: str | bytes, *, opcode: int | None = None) -> None:
        """发送掩码帧；超时或断线由调用方归为未知发送结果。"""
        raw = value.encode() if isinstance(value, str) else value
        if len(raw) > MAX_SIZE:
            raise ValueError('websocket_message_too_large')
        code = opcode if opcode is not None else (1 if isinstance(value, str) else 2)
        if code not in (1, 2, 8, 9, 10) or (code >= 8 and len(raw) > 125):
            raise ValueError('invalid_websocket_control_frame')
        mask = os.urandom(4)
        size = len(raw)
        header = bytes([0x80 | code, 0x80 | (size if size < 126 else 126 if size < 65536 else 127)])
        if size >= 126:
            header += struct.pack('!H' if size < 65536 else '!Q', size)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(raw))
        async with self.lock:
            self.writer.write(header + mask + masked)
            await asyncio.wait_for(self.writer.drain(), 10)

    async def receive(self) -> str | bytes:
        """读取一个完整消息，响应 ping；拒绝非法、过大或意外关闭的帧。"""
        chunks, kind, total = [], None, 0
        while True:
            first, second = await self.reader.readexactly(2)
            opcode, final = first & 15, bool(first & 128)
            if first & 0x70 or second & 0x80:
                raise ValueError('invalid_websocket_frame')
            size = second & 127
            if size == 126:
                size = struct.unpack('!H', await self.reader.readexactly(2))[0]
            elif size == 127:
                size = struct.unpack('!Q', await self.reader.readexactly(8))[0]
            if size > MAX_SIZE or (opcode >= 8 and (size > 125 or not final)):
                raise ValueError('invalid_websocket_size')
            data = await self.reader.readexactly(size)
            if opcode == 8:
                raise ConnectionError('websocket_closed')
            if opcode == 9:
                await self.send(data, opcode=10)
                continue
            if opcode == 10:
                continue
            if opcode in (1, 2) and kind is None:
                kind = opcode
            elif opcode != 0 or kind is None:
                raise ValueError('invalid_websocket_fragment')
            total += size
            if total > MAX_SIZE:
                raise ValueError('websocket_message_too_large')
            chunks.append(data)
            if final:
                body = b''.join(chunks)
                return body.decode('utf-8') if kind == 1 else body


@asynccontextmanager
async def connect(url: str, allowed_hosts: tuple[str, ...]):
    """只连接显式允许的 TLS 域名；不接受自定义端口、用户信息或重定向。"""
    parsed = urlsplit(url)
    host = parsed.hostname or ''
    if (parsed.scheme != 'wss' or parsed.username or parsed.password or parsed.port not in (None, 443)
            or not any(host == suffix or host.endswith('.' + suffix) for suffix in allowed_hosts)
            or parsed.fragment):
        raise ValueError('websocket_endpoint_not_allowed')
    from nexus_core.egress import validate_destination
    address = await validate_destination(host, 443)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(
        address, 443, ssl=ssl.create_default_context(), server_hostname=host), 15)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        path = (parsed.path or '/') + ('?' + parsed.query if parsed.query else '')
        if any(c in path for c in '\r\n'):
            raise ValueError('invalid_websocket_path')
        writer.write((f'GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\n'
                      f'Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        await asyncio.wait_for(writer.drain(), 10)
        headers = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 15)
        lines = headers.decode('latin1').split('\r\n')
        fields = {name.strip().lower(): value.strip() for name, value in
                  (line.split(':', 1) for line in lines[1:] if ':' in line)}
        expected = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        if (lines[0].split()[1] != '101' or fields.get('sec-websocket-accept', '').strip() != expected
                or fields.get('upgrade', '').lower() != 'websocket'
                or 'upgrade' not in fields.get('connection', '').lower() or 'sec-websocket-extensions' in fields):
            raise ConnectionError('websocket_upgrade_rejected')
        yield Socket(reader, writer)
    finally:
        writer.close()
        try:
            await asyncio.wait_for(writer.wait_closed(), 3)
        except (TimeoutError, OSError):
            pass
