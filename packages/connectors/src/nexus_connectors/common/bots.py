"""企微/钉钉/QQ 主动连接及飞书 OpenAPI 文字回复。

依据 WeKnora 与 octop-gateway 的私聊处理流程，协议端点固定，拒绝群聊与附件。
每次连接在外层 worker 的租约生命周期内运行；异常仅输出稳定错误码。
"""
from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

import httpx

from .im import DeliveryError, TextMessage
from .websocket import connect


async def request(client: httpx.AsyncClient, method: str, url: str, **kwargs) -> dict:
    """只返回 JSON 对象；HTTP 与业务错误不携带平台原文，防止凭据泄露。"""
    try:
        response = await client.request(method, url, **kwargs)
        if response.status_code >= 400:
            raise DeliveryError('platform_http_rejected', retry=response.status_code == 429)
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError()
        if data.get('code', data.get('errcode', 0)) not in (0, None):
            raise DeliveryError('platform_api_rejected')
        return data
    except (httpx.TransportError, ValueError) as exc:
        raise DeliveryError('platform_result_unknown') from None


def parse_message(kind: str, body: dict, context: str = '') -> TextMessage | None:
    """归一化私聊文字，平台 ID 必须存在；忽略群聊、机器人消息与未知类型。"""
    if kind == 'wecom_bot':
        if body.get('chattype') != 'single' or body.get('msgtype') != 'text':
            return None
        values = (body.get('msgid'), body.get('from', {}).get('userid'),
                  body.get('chatid') or body.get('from', {}).get('userid'), body.get('text', {}).get('content'))
    elif kind == 'dingtalk':
        if body.get('conversationType') != '1' or body.get('msgtype') != 'text':
            return None
        values = (body.get('msgId'), body.get('senderStaffId'),
                  body.get('conversationId'), body.get('text', {}).get('content'))
    elif kind == 'qq':
        values = (body.get('id'), body.get('author', {}).get('user_openid'),
                  body.get('author', {}).get('user_openid'), body.get('content'))
    else:
        event = body.get('event', {})
        message, sender = event.get('message', {}), event.get('sender', {})
        if (body.get('header', {}).get('event_type') != 'im.message.receive_v1'
                or message.get('chat_type') != 'p2p' or message.get('message_type') != 'text'
                or sender.get('sender_type') != 'user'):
            return None
        content = json.loads(message.get('content', '{}'))
        values = (message.get('message_id'), sender.get('sender_id', {}).get('open_id'),
                  message.get('chat_id'), content.get('text'))
    if not all(isinstance(v, str) and v for v in values):
        return None
    return TextMessage(*values, context)


class Bot:
    """单条连接的协议实例，不跨 worker 或 Run 共享凭据。"""
    def __init__(self, kind: str, config: dict):
        self.kind, self.config = kind, config
        self.socket = None
        self.sequence = None
        self.token = ''
        self.session_id = None
        self.last_ack = time.monotonic()
        self.respond_lock = asyncio.Lock()
        self.acks: dict[str, asyncio.Future] = {}

    @staticmethod
    async def request(client, method, url, **kwargs):
        return await request(client, method, url, **kwargs)

    @staticmethod
    def parse_message(kind, body, context=''):
        return parse_message(kind, body, context)

    async def headers(self, client: httpx.AsyncClient) -> dict[str, str]:
        """请求平台访问令牌；响应中的秘密只保留在连接实例内。"""
        c = self.config
        if self.kind == 'qq':
            data = await self.request(client, 'POST', 'https://api.bot.qq.com/app/getAppAccessToken',
                                 json={'appId': c['app_id'], 'clientSecret': c['app_secret']})
            self.token = data['access_token']
            return {'Authorization': f'QQBot {self.token}'}
        if self.kind == 'dingtalk':
            data = await self.request(client, 'POST', 'https://api.dingtalk.com/v1.0/oauth2/accessToken',
                                 json={'appKey': c['app_id'], 'appSecret': c['app_secret']})
            return {'x-acs-dingtalk-access-token': data['accessToken']}
        data = await self.request(client, 'POST', 'https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal',
                             json={'app_id': c['app_id'], 'app_secret': c['app_secret']})
        return {'Authorization': f"Bearer {data['tenant_access_token']}"}

    async def send_text(self, recipient: str, text: str, context: str = '', *, delivery_id: str = '', finish: bool = True, message_sequence: int = 1) -> None:
        """发送文字；网络超时视为未知结果，不自动重发。企微须使用当前长连接。"""
        if self.kind == 'wecom_bot':
            async with self.respond_lock:
                return await self._respond_wecom(text, context, delivery_id, finish)
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            headers = await self.headers(client)
            if self.kind == 'qq':
                payload = {'content': text, 'msg_type': 0, 'msg_seq': message_sequence}
                if context:
                    payload['msg_id'] = context
                await self.request(client, 'POST', f'https://api.bot.qq.com/v2/users/{quote(recipient, safe="")}/messages',
                    headers=headers, json=payload)
            elif self.kind == 'dingtalk':
                await self.request(client, 'POST', 'https://api.dingtalk.com/v1.0/robot/oToMessages/batchSend',
                    headers=headers, json={'robotCode': self.config['app_id'], 'userIds': [recipient],
                        'msgKey': 'sampleText', 'msgParam': json.dumps({'content': text})})
            else:
                await self.request(client, 'POST', 'https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=open_id',
                    headers=headers, json={'receive_id': recipient, 'msg_type': 'text',
                        'content': json.dumps({'text': text}), **({'uuid': delivery_id} if delivery_id else {})})

    async def _respond_wecom(self, text: str, context: str, delivery_id: str, finish: bool) -> None:
        """同一连接串行等待响应确认，避免初始流与最终流覆盖 ACK 等待者。"""
        if self.socket is None:
            raise DeliveryError('connection_unavailable', retry=True)
        req_id = context
        if not req_id:
            raise DeliveryError('reply_context_missing')
        future = asyncio.get_running_loop().create_future()
        self.acks[req_id] = future
        try:
            await self.socket.send(json.dumps({'cmd': 'aibot_respond_msg', 'headers': {'req_id': req_id},
                'body': {'msgtype': 'stream', 'stream': {'id': delivery_id or uuid4().hex,
                                                     'finish': finish, 'content': text}}}))
            await asyncio.wait_for(future, 10)
        finally:
            self.acks.pop(req_id, None)
        return

    async def run(self, inbound, ready=None) -> None:
        """运行一代连接；只有 Inbox 持久化成功才 ACK。重连由外层租约管理器负责。"""
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            if self.kind == 'wecom_bot':
                url, hosts = self.config.get('ws_endpoint') or 'wss://openws.work.weixin.qq.com', ('work.weixin.qq.com', urlsplit(url).hostname or '')
            elif self.kind == 'dingtalk':
                data = await self.request(client, 'POST', 'https://api.dingtalk.com/v1.0/gateway/connections/open',
                    json={'clientId': self.config['app_id'], 'clientSecret': self.config['app_secret'],
                          'subscriptions': [{'type': 'CALLBACK', 'topic': '/v1.0/im/bot/messages/get'}],
                          'ua': 'hyoga-nexus/0.1', 'localIp': ''})
                url = data['endpoint'] + '?' + urlencode({'ticket': data['ticket']})
                hosts = ('dingtalk.com',)
            else:
                headers = await self.headers(client)
                data = await self.request(client, 'GET', str(self.config.get('api_base_url') or 'https://api.bot.qq.com').rstrip('/') + '/gateway/bot', headers=headers)
                url, hosts = self.config.get('gateway_url') or data['url'], ('qq.com', urlsplit(self.config.get('gateway_url') or 'wss://api.bot.qq.com').hostname or '')
        async with connect(url, hosts) as socket:
            self.socket = socket
            heartbeat = None
            try:
                if self.kind == 'wecom_bot':
                    await socket.send(json.dumps({'cmd': 'aibot_subscribe', 'headers': {'req_id': 'subscribe'},
                                                  'body': {'bot_id': self.config['bot_id'], 'secret': self.config['secret']}}))
                    heartbeat = asyncio.create_task(self._heartbeat(30))
                elif self.kind == 'dingtalk':
                    heartbeat = asyncio.create_task(self._heartbeat(30))
                if ready:
                    ready()
                while True:
                    raw = await asyncio.wait_for(socket.receive(), 100)
                    frame = json.loads(raw)
                    if self.kind == 'wecom_bot':
                        req_id = frame.get('headers', {}).get('req_id', '')
                        if 'errcode' in frame:
                            future = self.acks.get(req_id)
                            if future and not future.done():
                                if frame['errcode']:
                                    future.set_exception(DeliveryError('platform_api_rejected'))
                                else:
                                    future.set_result(None)
                            elif frame['errcode']:
                                raise DeliveryError('platform_auth_rejected')
                        if frame.get('cmd') == 'aibot_msg_callback':
                            message = self.parse_message(self.kind, frame.get('body', {}), req_id)
                            if message:
                                await inbound(message)
                    elif self.kind == 'dingtalk':
                        headers = frame.get('headers', {})
                        if frame.get('type') == 'CALLBACK' and headers.get('topic') == '/v1.0/im/bot/messages/get':
                            message = self.parse_message(self.kind, json.loads(frame.get('data') or '{}'))
                            if message:
                                await inbound(message)
                        await socket.send(json.dumps({'code': 200, 'headers': {'messageId': headers.get('messageId', ''),
                            'contentType': 'application/json'}, 'message': 'OK', 'data': json.dumps({'response': 'OK'}) if frame.get('type') == 'CALLBACK' else frame.get('data', '{}')}))
                        if frame.get('type') == 'SYSTEM' and headers.get('topic') == 'disconnect':
                            return
                    else:
                        op = frame.get('op')
                        if op == 10:
                            interval = max(1, min(60, frame['d']['heartbeat_interval'] / 1000))
                            if heartbeat:
                                heartbeat.cancel()
                                await asyncio.gather(heartbeat, return_exceptions=True)
                            heartbeat = asyncio.create_task(self._heartbeat(interval))
                            self.last_ack = time.monotonic()
                            if self.session_id and self.sequence is not None:
                                await socket.send(json.dumps({'op': 6, 'd': {'token': f'QQBot {self.token}',
                                    'session_id': self.session_id, 'seq': self.sequence}}))
                            else:
                                await socket.send(json.dumps({'op': 2, 'd': {'token': f'QQBot {self.token}',
                                    'intents': 1 << 25, 'shard': [0, 1], 'properties': {'$os': 'linux'}}}))
                        elif op == 0:
                            # Resume only past durably accepted events, so a failed Inbox
                            # write is not skipped on the next gateway connection.
                            if frame.get('t') == 'READY':
                                self.session_id = frame.get('d', {}).get('session_id')
                            if frame.get('t') == 'C2C_MESSAGE_CREATE':
                                body = frame.get('d', {})
                                message = self.parse_message(self.kind, body, body.get('id', ''))
                                if message:
                                    await inbound(message)
                            self.sequence = frame.get('s')
                        elif op == 11:
                            self.last_ack = time.monotonic()
                        elif op in (7, 9):
                            if op == 9 and not frame.get('d'):
                                self.session_id, self.sequence = None, None
                            raise ConnectionError('qq_reconnect')
            finally:
                self.socket = None
                if heartbeat:
                    heartbeat.cancel()
                    await asyncio.gather(heartbeat, return_exceptions=True)

    async def _heartbeat(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            if self.kind == 'wecom_bot':
                await self.socket.send(json.dumps({'cmd': 'ping', 'headers': {'req_id': uuid4().hex}}))
            elif self.kind == 'qq':
                if time.monotonic() - self.last_ack > interval * 3:
                    self.socket.writer.close()
                    return
                await self.socket.send(json.dumps({'op': 1, 'd': self.sequence}))
            else:
                await self.socket.send(b'', opcode=9)
