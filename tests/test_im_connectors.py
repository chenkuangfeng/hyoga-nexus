"""固定 IM 端点、私聊过滤、帧边界与投递错误分类。"""
import asyncio
import json
import struct
from contextlib import asynccontextmanager

import httpx
import pytest

from nexus_connectors.common import bots
from nexus_connectors.common.im import DeliveryError
from nexus_connectors.common.websocket import Socket, connect


@pytest.mark.parametrize('kind,payload', [
    ('wecom_bot', {'msgid': 'm', 'chattype': 'single', 'msgtype': 'text', 'from': {'userid': 'u'}, 'text': {'content': 'hi'}}),
    ('dingtalk', {'msgId': 'm', 'conversationType': '1', 'conversationId': 'c', 'msgtype': 'text', 'senderStaffId': 'u', 'text': {'content': 'hi'}}),
    ('qq', {'id': 'm', 'author': {'user_openid': 'u'}, 'content': 'hi'}),
    ('feishu', {'header': {'event_type': 'im.message.receive_v1'}, 'event': {'sender': {'sender_type': 'user', 'sender_id': {'open_id': 'u'}}, 'message': {'chat_type': 'p2p', 'message_type': 'text', 'message_id': 'm', 'chat_id': 'c', 'content': '{"text":"hi"}'}}}),
])
def test_direct_text_mapping_and_group_filter(kind, payload):
    message = bots.parse_message(kind, payload)
    assert (message.id, message.sender, message.text) == ('m', 'u', 'hi')
    if kind == 'wecom_bot':
        payload['chattype'] = 'group'
    elif kind == 'dingtalk':
        payload['conversationType'] = '2'
    elif kind == 'feishu':
        payload['event']['message']['chat_type'] = 'group'
    else:
        payload['author'] = {}
    assert bots.parse_message(kind, payload) is None


class Writer:
    def __init__(self):
        self.data = bytearray()
    def write(self, data):
        self.data.extend(data)
    async def drain(self):
        pass


def test_websocket_fragment_ping_and_client_mask():
    async def run():
        reader, writer = asyncio.StreamReader(), Writer()
        # Split text with an intervening server ping.
        reader.feed_data(b'\x01\x02he\x89\x01p\x80\x03llo')
        socket = Socket(reader, writer)
        assert await socket.receive() == 'hello'
        assert writer.data[0] == 0x8A and writer.data[1] == 0x81
        mask = writer.data[2:6]
        assert writer.data[6] ^ mask[0] == ord('p')
        writer.data.clear()
        await socket.send('hello')
        assert writer.data[:2] == b'\x81\x85'
        mask = writer.data[2:6]
        assert bytes(v ^ mask[i % 4] for i, v in enumerate(writer.data[6:])) == b'hello'
    asyncio.run(run())


@pytest.mark.parametrize('data', [b'\x81\x80', b'\xc1\x00', b'\x09\x00', b'\x80\x00', b'\x82\x7f' + struct.pack('!Q', 2**30)])
def test_websocket_rejects_invalid_frames(data):
    async def run():
        reader = asyncio.StreamReader()
        reader.feed_data(data)
        with pytest.raises(ValueError):
            await Socket(reader, Writer()).receive()
    asyncio.run(run())


@pytest.mark.parametrize('url', ['ws://api.dingtalk.com', 'wss://evil.example', 'wss://qq.com.evil.example', 'wss://user@api.bot.qq.com', 'wss://api.bot.qq.com:8443'])
def test_gateway_hosts_fail_closed(url):
    async def run():
        with pytest.raises(ValueError):
            async with connect(url, ('qq.com', 'dingtalk.com')):
                pass
    asyncio.run(run())


def test_http_transport_unknown_is_not_retryable():
    async def run():
        async def timeout(request):
            raise httpx.ReadTimeout('contains secret', request=request)
        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
            with pytest.raises(DeliveryError) as error:
                await bots.request(client, 'POST', 'https://api.bot.qq.com/test')
            assert str(error.value) == 'platform_result_unknown' and not error.value.retry
    asyncio.run(run())


def test_dingtalk_ack_only_after_durable_acceptance(monkeypatch):
    class FakeSocket:
        def __init__(self):
            self.sent = []
            self.count = 0
        async def receive(self):
            self.count += 1
            if self.count > 1:
                raise ConnectionError()
            return json.dumps({'type': 'CALLBACK', 'headers': {'messageId': 'frame', 'topic': '/v1.0/im/bot/messages/get'},
                'data': json.dumps({'msgId': 'm', 'conversationType': '1', 'conversationId': 'c', 'senderStaffId': 'u',
                                    'msgtype': 'text', 'text': {'content': 'hi'}})})
        async def send(self, value, **kwargs):
            self.sent.append(json.loads(value))
    socket = FakeSocket()
    async def request(*args, **kwargs):
        return {'endpoint': 'wss://test.dingtalk.com', 'ticket': 'ticket'}
    @asynccontextmanager
    async def fake_connect(url, hosts):
        yield socket
    monkeypatch.setattr(bots, 'request', request)
    monkeypatch.setattr(bots, 'connect', fake_connect)
    async def run():
        received = []
        async def inbound(message):
            assert socket.sent == []
            received.append(message)
        with pytest.raises(ConnectionError):
            await bots.Bot('dingtalk', {'app_id': 'a', 'app_secret': 's'}).run(inbound)
        assert received[0].id == 'm' and socket.sent[0]['code'] == 200
        socket.count, socket.sent = 0, []
        async def fail(message):
            raise RuntimeError('database failed')
        with pytest.raises(RuntimeError):
            await bots.Bot('dingtalk', {'app_id': 'a', 'app_secret': 's'}).run(fail)
        assert socket.sent == []
    asyncio.run(run())


def test_tls_upgrade_preserves_case_sensitive_accept_header(monkeypatch):
    import base64
    import hashlib
    from nexus_connectors.common import websocket
    class HandshakeWriter(Writer):
        def __init__(self):
            super().__init__()
            self.closed = False
        def close(self):
            self.closed = True
        async def wait_closed(self):
            pass
    async def run():
        reader, writer = asyncio.StreamReader(), HandshakeWriter()
        monkeypatch.setattr(websocket.os, 'urandom', lambda count: b'a' * count)
        key = base64.b64encode(b'a' * 16).decode()
        accept = base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        reader.feed_data(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: WebSocket\r\n'
                          'Connection: keep-alive, Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n').encode())
        async def open_connection(host, port, **kwargs):
            assert host == '93.184.216.34' and port == 443
            assert kwargs['server_hostname'] == 'openws.work.weixin.qq.com' and kwargs['ssl'].check_hostname
            return reader, writer
        from nexus_core import egress
        async def destination(host, port):
            assert host == 'openws.work.weixin.qq.com' and port == 443
            return '93.184.216.34'
        monkeypatch.setattr(egress, 'validate_destination', destination)
        monkeypatch.setattr(websocket.asyncio, 'open_connection', open_connection)
        async with connect('wss://openws.work.weixin.qq.com', ('openws.work.weixin.qq.com',)) as socket:
            assert socket.writer is writer
        assert writer.closed and b'Sec-WebSocket-Key: ' + key.encode() in writer.data
    asyncio.run(run())


def test_qq_resume_sequence_does_not_skip_failed_inbox(monkeypatch):
    class FakeSocket:
        def __init__(self):
            self.frames = iter([
                {'op': 10, 'd': {'heartbeat_interval': 40000}},
                {'op': 0, 's': 1, 't': 'READY', 'd': {'session_id': 'session'}},
                {'op': 0, 's': 2, 't': 'C2C_MESSAGE_CREATE', 'd': {'id': 'm', 'author': {'user_openid': 'u'}, 'content': 'hi'}},
            ])
        async def receive(self):
            return json.dumps(next(self.frames))
        async def send(self, *args, **kwargs):
            pass
    async def request(client, method, url, **kwargs):
        return {'access_token': 'token'} if url.endswith('getAppAccessToken') else {'url': 'wss://api.bot.qq.com'}
    @asynccontextmanager
    async def fake_connect(*args):
        yield FakeSocket()
    monkeypatch.setattr(bots, 'request', request)
    monkeypatch.setattr(bots, 'connect', fake_connect)
    async def run():
        bot = bots.Bot('qq', {'app_id': 'a', 'app_secret': 's'})
        async def fail(message):
            raise RuntimeError('Inbox write failed')
        with pytest.raises(RuntimeError):
            await bot.run(fail)
        assert bot.sequence == 1 and bot.session_id == 'session'
    asyncio.run(run())
