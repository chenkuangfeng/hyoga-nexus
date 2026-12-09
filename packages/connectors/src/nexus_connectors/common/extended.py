"""WeKnora 十平台文字收发映射及可取消连接生命周期。

Slack Socket Mode、Telegram long-poll、飞书/Lark protobuf 长连接在调用者的
事件循环内运行，取消即关闭 socket/client；回调认证由 API 装配。SDK 只用于
飞书 wire schema，不使用其全局事件循环、无界重连或记录连接票据的日志。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
from urllib.parse import quote, urlsplit, parse_qs, urlencode

import httpx

from nexus_core.egress import check_url, validate_destination
from .bots import Bot as LegacyBot, request, parse_message as legacy_parse
from .im import DeliveryError, TextMessage
from .websocket import connect


def _parse_text(kind: str, body: dict, context: str = '') -> TextMessage | None:
    """归一化平台事件；过滤自身消息，保留会话目标与话题用于回复。"""
    if kind in ('wecom_bot', 'dingtalk', 'qq', 'feishu', 'lark'):
        return legacy_parse('feishu' if kind == 'lark' else kind, body, context)
    if kind == 'slack':
        event = body.get('event', {})
        if event.get('type') not in ('message', 'app_mention') or event.get('bot_id') or event.get('subtype'):
            return None
        if event.get('channel_type') not in (None, 'im') and event.get('type') != 'app_mention':
            return None
        sender, chat, text = event.get('user'), event.get('channel'), event.get('text')
        mid = body.get('event_id') or event.get('ts')
        context = json.dumps({'chat': chat, 'thread': event.get('thread_ts', '')})
    elif kind == 'telegram':
        event = body.get('message', {})
        if event.get('from', {}).get('is_bot') or event.get('chat', {}).get('type') != 'private':
            return None
        sender, chat, text = str(event.get('from', {}).get('id', '')), str(event.get('chat', {}).get('id', '')), event.get('text')
        mid = str(body.get('update_id', ''))
        context = json.dumps({'chat': chat, 'thread': event.get('message_thread_id', '')})
    elif kind == 'mattermost':
        sender, chat, text = body.get('user_id'), body.get('channel_id'), body.get('text')
        mid = body.get('post_id')
        context = json.dumps({'chat': chat, 'thread': body.get('root_id') or mid})
    elif kind == 'yunzhijia':
        if body.get('type') != 2:
            return None
        sender = body.get('operatorOpenid') or body.get('operatorOid') or body.get('senderId')
        chat, text, mid = body.get('groupId') or sender, body.get('content'), body.get('msgId')
        context = json.dumps({'chat': chat, 'thread': mid})
    else:
        return None
    if not all(isinstance(value, str) and value.strip() for value in (mid, sender, chat, text)):
        return None
    return TextMessage(mid, sender, chat, text, context)


def parse_message(kind: str, body: dict, context: str = '') -> TextMessage | None:
    """附件保留为不可信引用；只在真实成员准入后下载。"""
    from copy import deepcopy
    from dataclasses import replace
    from .files import descriptors
    files = descriptors(kind, body)
    normalized = deepcopy(body) if files else body
    if files:
        if kind == 'wecom_bot':
            normalized.update(msgtype='text', text={'content': '请查看附件'})
        elif kind == 'dingtalk':
            normalized.update(msgtype='text', text={'content': '请查看附件'})
        elif kind in ('feishu', 'lark'):
            normalized['event']['message'].update(message_type='text', content=json.dumps({'text': '请查看附件'}))
        elif kind == 'slack':
            normalized['event'].pop('subtype', None)
            normalized['event']['text'] = normalized['event'].get('text') or '请查看附件'
        elif kind == 'telegram':
            normalized['message']['text'] = normalized['message'].get('text') or normalized['message'].get('caption') or '请查看附件'
        elif kind == 'mattermost':
            normalized['text'] = normalized.get('text') or '请查看附件'
        elif kind == 'qq':
            normalized['content'] = normalized.get('content') or '请查看附件'
    message = _parse_text(kind, normalized, context)
    return replace(message, files=files) if message else None


async def safe_request(client: httpx.AsyncClient, method: str, url: str, **kwargs) -> dict:
    """逐请求校验并固定公网 IP；不跟随重定向，不泄露 token URL。"""
    _, host, port = check_url(url, (443,))
    address = await validate_destination(host, port)
    parsed = urlsplit(url)
    literal = f'[{address}]' if ':' in address else address
    pinned = parsed._replace(netloc=literal).geturl()
    headers = {'Host': parsed.netloc, **kwargs.pop('headers', {})}
    return await request(client, method, pinned, headers=headers, extensions={'sni_hostname': host}, **kwargs)


class Bot(LegacyBot):
    """扩展已实现的企微/钉钉/QQ，所有状态按单连接实例隔离。"""
    @staticmethod
    async def request(client, method, url, **kwargs):
        return await safe_request(client, method, url, **kwargs)

    @staticmethod
    def parse_message(kind, body, context=''):
        return parse_message(kind, body, context)

    def base(self) -> str:
        default = {'feishu': 'https://open.feishu.cn', 'lark': 'https://open.larksuite.com',
                   'slack': 'https://slack.com', 'qq': 'https://api.bot.qq.com'}
        return str(self.config.get('api_base_url') or default.get(self.kind, '')).rstrip('/')

    async def headers(self, client: httpx.AsyncClient) -> dict[str, str]:
        if self.kind in ('feishu', 'lark'):
            data = await safe_request(client, 'POST', self.base() + '/open-apis/auth/v3/tenant_access_token/internal',
                json={'app_id': self.config['app_id'], 'app_secret': self.config['app_secret']})
            return {'Authorization': f"Bearer {data['tenant_access_token']}"}
        if self.kind in ('slack', 'mattermost'):
            return {'Authorization': f"Bearer {self.config['bot_token']}"}
        return await super().headers(client)

    async def send_text(self, recipient: str, text: str, context: str = '', *, delivery_id: str = '', finish: bool = True, message_sequence: int = 1) -> None:
        """按平台目标投递；群目标来自已验证上下文，不能由普通配置扩大读取范围。"""
        if self.kind in ('wecom_bot', 'dingtalk'):
            return await super().send_text(recipient, text, context, delivery_id=delivery_id, finish=finish, message_sequence=message_sequence)
        try:
            target = json.loads(context) if context.startswith('{') else {}
        except ValueError:
            raise DeliveryError('reply_context_invalid') from None
        chat, thread = target.get('chat') or recipient, target.get('thread')
        async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
            if self.kind in ('feishu', 'lark'):
                headers = await self.headers(client)
                await safe_request(client, 'POST', self.base() + '/open-apis/im/v1/messages?receive_id_type=open_id',
                    headers=headers, json={'receive_id': recipient, 'msg_type': 'text', 'content': json.dumps({'text': text}),
                        **({'uuid': delivery_id} if delivery_id else {})})
            elif self.kind == 'qq':
                headers = await self.headers(client)
                payload = {'content': text, 'msg_type': 0, 'msg_seq': message_sequence}
                if context:
                    payload['msg_id'] = context
                await safe_request(client, 'POST', self.base() + f'/v2/users/{quote(recipient, safe="")}/messages',
                    headers=headers, json=payload)
            elif self.kind == 'slack':
                data = await safe_request(client, 'POST', self.base() + '/api/chat.postMessage', headers=await self.headers(client),
                    json={'channel': chat, 'text': text, **({'thread_ts': thread} if thread else {})})
                if not data.get('ok'):
                    raise DeliveryError('platform_api_rejected')
            elif self.kind == 'telegram':
                data = await safe_request(client, 'POST', f"https://api.telegram.org/bot{self.config['bot_token']}/sendMessage",
                    json={'chat_id': chat, 'text': text, **({'message_thread_id': thread} if thread else {})})
                if not data.get('ok'):
                    raise DeliveryError('platform_api_rejected')
            elif self.kind == 'mattermost':
                await safe_request(client, 'POST', self.config['site_url'].rstrip('/') + '/api/v4/posts',
                    headers=await self.headers(client), json={'channel_id': chat, 'message': text,
                    **({'root_id': thread} if thread and not self.config.get('post_to_main') else {})})
            elif self.kind == 'yunzhijia':
                # One configured robot has one outbound webhook; callbacks choose notified users.
                data = await safe_request(client, 'POST', self.config['send_msg_url'], json={'msgtype': 2, 'content': text,
                    'notifyParams': [{'type': 'openIds', 'values': [recipient]}], 'param': {'formatType': 'markdown'}})
                if data.get('success') is False:
                    raise DeliveryError('platform_api_rejected')
            else:
                raise DeliveryError('unsupported_channel')

    async def send_file(
        self,
        recipient: str,
        filename: str,
        data: bytes,
        mime: str = 'application/octet-stream',
        context: str = '',
        *,
        delivery_id: str = '',
        message_sequence: int = 1,
    ) -> None:
        """Upload and send one image/file attachment on QQ, Feishu/Lark or DingTalk."""
        ext = os.path.splitext(filename)[1].lower()
        is_image = ext in ('.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp') or mime.lower().startswith('image/')
        async with httpx.AsyncClient(timeout=45, follow_redirects=False, trust_env=False) as client:
            headers = await self.headers(client)
            if self.kind == 'qq':
                if is_image and ext != '.bmp':
                    file_type = 1
                elif ext == '.mp4' or mime.lower().startswith('video/'):
                    file_type = 2
                elif ext in ('.silk', '.amr', '.mp3', '.wav') or mime.lower().startswith('audio/'):
                    file_type = 3
                else:
                    file_type = 4
                uploaded = await safe_request(
                    client,
                    'POST',
                    self.base() + f'/v2/users/{quote(recipient, safe="")}/files',
                    headers=headers,
                    json={
                        'file_type': file_type,
                        'file_data': base64.b64encode(data).decode('ascii'),
                        'srv_send_msg': False,
                    },
                )
                file_info = uploaded.get('file_info')
                if not file_info:
                    raise DeliveryError('platform_api_rejected')
                msg_payload: dict[str, object] = {
                    'msg_type': 7,
                    'media': {'file_info': file_info},
                    'msg_seq': message_sequence,
                }
                if context:
                    msg_payload['msg_id'] = context
                await safe_request(
                    client,
                    'POST',
                    self.base() + f'/v2/users/{quote(recipient, safe="")}/messages',
                    headers=headers,
                    json=msg_payload,
                )
            elif self.kind in ('feishu', 'lark'):
                if is_image and len(data) <= 10 * 1024 * 1024:
                    uploaded = await safe_request(
                        client,
                        'POST',
                        self.base() + '/open-apis/im/v1/images',
                        headers=headers,
                        data={'image_type': 'message'},
                        files={'image': (filename, data, mime)},
                    )
                    image_key = (uploaded.get('data') or {}).get('image_key')
                    if not image_key:
                        raise DeliveryError('platform_api_rejected')
                    msg_type, content = 'image', json.dumps({'image_key': image_key})
                else:
                    feishu_type = {
                        '.opus': 'opus',
                        '.mp4': 'mp4',
                        '.pdf': 'pdf',
                        '.doc': 'doc',
                        '.docx': 'doc',
                        '.xls': 'xls',
                        '.xlsx': 'xls',
                        '.ppt': 'ppt',
                        '.pptx': 'ppt',
                    }.get(ext, 'stream')
                    uploaded = await safe_request(
                        client,
                        'POST',
                        self.base() + '/open-apis/im/v1/files',
                        headers=headers,
                        data={'file_type': feishu_type, 'file_name': filename},
                        files={'file': (filename, data, mime)},
                    )
                    file_key = (uploaded.get('data') or {}).get('file_key')
                    if not file_key:
                        raise DeliveryError('platform_api_rejected')
                    msg_type, content = 'file', json.dumps({'file_key': file_key})
                await safe_request(
                    client,
                    'POST',
                    self.base() + '/open-apis/im/v1/messages?receive_id_type=open_id',
                    headers=headers,
                    json={
                        'receive_id': recipient,
                        'msg_type': msg_type,
                        'content': content,
                        **({'uuid': delivery_id} if delivery_id else {}),
                    },
                )
            elif self.kind == 'dingtalk':
                access_token = headers.get('x-acs-dingtalk-access-token') or ''
                upload_image = is_image and len(data) <= 10 * 1024 * 1024
                upload_type = 'image' if upload_image else 'file'
                uploaded = await safe_request(
                    client,
                    'POST',
                    'https://oapi.dingtalk.com/media/upload?' + urlencode({'access_token': access_token, 'type': upload_type}),
                    files={'media': (filename, data, mime)},
                )
                media_id = uploaded.get('media_id')
                if not media_id:
                    raise DeliveryError('platform_api_rejected')
                if upload_image:
                    msg_key, msg_param = 'sampleImageMsg', {'photoURL': media_id}
                else:
                    msg_key = 'sampleFile'
                    msg_param = {
                        'mediaId': media_id,
                        'fileName': filename,
                        'fileType': ext.lstrip('.') or 'file',
                    }
                await safe_request(
                    client,
                    'POST',
                    'https://api.dingtalk.com/v1.0/robot/oToMessages/batchSend',
                    headers=headers,
                    json={
                        'robotCode': self.config['app_id'],
                        'userIds': [recipient],
                        'msgKey': msg_key,
                        'msgParam': json.dumps(msg_param, ensure_ascii=False),
                    },
                )
            else:
                raise DeliveryError('attachment_not_supported')

    async def send_typing(self, recipient: str, context: str = '') -> None:
        """Send a native typing indicator when the platform supports one (best-effort)."""
        if self.kind not in ('telegram', 'mattermost'):
            return
        try:
            target = json.loads(context) if context.startswith('{') else {}
        except ValueError:
            return
        chat, thread = target.get('chat') or recipient, target.get('thread')
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            if self.kind == 'telegram':
                await safe_request(client, 'POST', f"https://api.telegram.org/bot{self.config['bot_token']}/sendChatAction",
                    json={'chat_id': chat, 'action': 'typing', **({'message_thread_id': thread} if thread else {})})
            elif self.kind == 'mattermost':
                await safe_request(client, 'POST', self.config['site_url'].rstrip('/') + '/api/v4/users/me/typing',
                    headers=await self.headers(client), json={'channel_id': chat, **({'parent_id': thread} if thread else {})})

    async def run(self, inbound, ready=None) -> None:
        if self.kind in ('wecom_bot', 'dingtalk', 'qq'):
            return await super().run(inbound, ready)
        if self.kind == 'yunzhijia':
            return await self._yunzhijia(inbound)
        if self.kind == 'telegram':
            return await self._telegram(inbound)
        if self.kind == 'slack':
            return await self._slack(inbound)
        if self.kind in ('feishu', 'lark'):
            return await self._feishu(inbound)
        raise DeliveryError('unsupported_connection_mode')

    async def _telegram(self, inbound):
        """保持 SDK 相同的 getUpdates 语义；仅在持久化成功后推进 offset。"""
        offset = 0
        async with httpx.AsyncClient(timeout=40, follow_redirects=False, trust_env=False) as client:
            base = f"https://api.telegram.org/bot{self.config['bot_token']}"
            await safe_request(client, 'POST', base + '/deleteWebhook', json={'drop_pending_updates': False})
            while True:
                data = await safe_request(client, 'POST', base + '/getUpdates', json={'offset': offset, 'timeout': 25, 'allowed_updates': ['message']})
                if not data.get('ok'):
                    raise DeliveryError('platform_api_rejected')
                for event in data.get('result', []):
                    message = parse_message('telegram', event)
                    if message:
                        await inbound(message)
                    offset = int(event['update_id']) + 1

    async def _slack(self, inbound):
        async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
            data = await safe_request(client, 'POST', self.base() + '/api/apps.connections.open',
                headers={'Authorization': f"Bearer {self.config['app_token']}"})
            if not data.get('ok'):
                raise DeliveryError('platform_auth_rejected')
        async with connect(data['url'], ('slack.com',)) as socket:
            self.socket = socket
            try:
                while True:
                    frame = json.loads(await socket.receive())
                    if frame.get('type') == 'disconnect':
                        return
                    if frame.get('type') == 'events_api':
                        message = parse_message('slack', frame.get('payload', {}))
                        if message:
                            await inbound(message)
                        await socket.send(json.dumps({'envelope_id': frame['envelope_id']}))
            finally:
                self.socket = None

    async def _feishu(self, inbound):
        """基于锁定 lark-oapi 的 Frame schema；支持有界分片、心跳、ACK 和取消。"""
        from lark_oapi.ws.pb.pbbp2_pb2 import Frame
        async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
            result = await safe_request(client, 'POST', self.base() + '/callback/ws/endpoint',
                json={'AppID': self.config['app_id'], 'AppSecret': self.config['app_secret']})
        data = result['data']
        url = data['URL']
        service = int(parse_qs(urlsplit(url).query)['service_id'][0])
        interval = max(5, min(120, data.get('ClientConfig', {}).get('PingInterval', 30)))
        parts: dict[str, tuple[float, dict[int, bytes]]] = {}
        async with connect(url, ('feishu.cn', 'larksuite.com', urlsplit(self.base()).hostname or '')) as socket:
            self.socket = socket
            async def ping():
                while True:
                    frame = Frame(service=service, method=0)
                    h = frame.headers.add(); h.key, h.value = 'type', 'ping'
                    await socket.send(frame.SerializeToString())
                    await asyncio.sleep(interval)
            heartbeat = asyncio.create_task(ping())
            try:
                while True:
                    raw = await asyncio.wait_for(socket.receive(), interval * 3)
                    frame = Frame(); frame.ParseFromString(raw)
                    if frame.method != 1:
                        continue
                    headers = {item.key: item.value for item in frame.headers}
                    if headers.get('type') != 'event':
                        continue
                    total, seq = int(headers.get('sum', '1')), int(headers.get('seq', '0'))
                    payload = frame.payload
                    if total > 1:
                        now = asyncio.get_running_loop().time()
                        parts = {key: value for key, value in parts.items() if now - value[0] < 30}
                        if total > 128 or not 0 <= seq < total or len(parts) >= 128:
                            raise DeliveryError('platform_frame_too_large')
                        _, chunks = parts.setdefault(headers['message_id'], (now, {}))
                        chunks[seq] = payload
                        if sum(map(len, chunks.values())) > 1024 * 1024:
                            raise DeliveryError('platform_frame_too_large')
                        if len(chunks) != total:
                            continue
                        payload = b''.join(chunks[i] for i in range(total))
                        parts.pop(headers['message_id'])
                    message = parse_message(self.kind, json.loads(payload))
                    if message:
                        await inbound(message)
                    frame.payload = b'{"code":200}'
                    await socket.send(frame.SerializeToString())
            finally:
                self.socket = None
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)

    async def send_update(self, recipient: str, text: str, context: str, *, remote_id: str | None = None, delivery_id: str = '', finish: bool = False) -> str:
        """创建或更新同一条流消息；远端标识由平台账本持久化以跨进程续投。"""
        try:
            target = json.loads(context) if context.startswith('{') else {}
        except ValueError:
            raise DeliveryError('reply_context_invalid') from None
        chat, thread = target.get('chat') or recipient, target.get('thread')
        async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
            if self.kind == 'dingtalk':
                headers = await self.headers(client)
                track = remote_id or delivery_id
                if not remote_id:
                    await safe_request(client, 'POST', 'https://api.dingtalk.com/v1.0/card/instances/createAndDeliver', headers=headers,
                        json={'cardTemplateId': self.config['card_template_id'], 'outTrackId': track, 'callbackType': 'STREAM',
                            'cardData': {'cardParamMap': {'content': ''}}, 'userIdType': 1, 'openSpaceId': 'dtv1.card//IM_ROBOT.' + recipient,
                            'imRobotOpenSpaceModel': {'supportForward': True},
                            'imRobotOpenDeliverModel': {'robotCode': self.config['app_id'], 'spaceType': 'IM_ROBOT', 'extension': {}}})
                await safe_request(client, 'PUT', 'https://api.dingtalk.com/v1.0/card/streaming', headers=headers,
                    json={'outTrackId': track, 'guid': delivery_id, 'key': 'content', 'content': text, 'isFull': True, 'isFinalize': finish, 'isError': False})
                return track
            if self.kind in ('feishu', 'lark'):
                headers = await self.headers(client)
                if remote_id:
                    await safe_request(client, 'PATCH', self.base() + '/open-apis/im/v1/messages/' + quote(remote_id, safe=''),
                        headers=headers, json={'content': json.dumps({'text': text})})
                    return remote_id
                result = await safe_request(client, 'POST', self.base() + '/open-apis/im/v1/messages?receive_id_type=open_id',
                    headers=headers, json={'receive_id': recipient, 'msg_type': 'text', 'content': json.dumps({'text': text}), 'uuid': delivery_id})
                return result['data']['message_id']
            if self.kind == 'slack':
                result = await safe_request(client, 'POST', self.base() + '/api/' + ('chat.update' if remote_id else 'chat.postMessage'),
                    headers=await self.headers(client), json={'channel': chat, 'text': text,
                        **({'ts': remote_id} if remote_id else {'thread_ts': thread} if thread else {})})
                if not result.get('ok'):
                    raise DeliveryError('platform_api_rejected')
                return result['ts']
            if self.kind == 'telegram':
                result = await safe_request(client, 'POST', f"https://api.telegram.org/bot{self.config['bot_token']}/" + ('editMessageText' if remote_id else 'sendMessage'),
                    json={'chat_id': chat, 'text': text, **({'message_id': remote_id} if remote_id else {'message_thread_id': thread} if thread else {})})
                if not result.get('ok'):
                    raise DeliveryError('platform_api_rejected')
                return str(result['result']['message_id'])
            if self.kind == 'mattermost':
                url = self.config['site_url'].rstrip('/') + '/api/v4/posts'
                result = await safe_request(client, 'PUT' if remote_id else 'POST', url + ('/' + quote(remote_id, safe='') if remote_id else ''),
                    headers=await self.headers(client), json={'channel_id': chat, 'message': text,
                        **({'id': remote_id} if remote_id else {'root_id': thread} if thread and not self.config.get('post_to_main') else {})})
                return result['id']
            raise DeliveryError('stream_update_not_supported')


    async def _yunzhijia(self, inbound):
        """沿用 WeKnora 的 yzjtoken 引导、心跳和 directpush ACK 协议。"""
        parsed = urlsplit(self.config['send_msg_url'])
        token = parse_qs(parsed.query)['yzjtoken'][0]
        url = parsed._replace(scheme='wss', path='/xuntong/websocket', query=urlencode({'yzjtoken': token})).geturl()
        async with connect(url, (parsed.hostname,)) as socket:
            self.socket = socket
            async def heartbeat():
                while True:
                    await asyncio.sleep(15)
                    await socket.send(b'', opcode=9)
            ping = asyncio.create_task(heartbeat())
            try:
                while True:
                    raw = await asyncio.wait_for(socket.receive(), 45)
                    if raw in ('ping', '"ping"'):
                        await socket.send('pong'); continue
                    if raw in ('pong', '"pong"'):
                        continue
                    frame = json.loads(raw)
                    if not isinstance(frame, dict):
                        continue
                    event = frame.get('msg') if frame.get('type') == 'robotMessage' else frame
                    if isinstance(event, str): event = json.loads(event)
                    message = parse_message('yunzhijia', event) if isinstance(event, dict) else None
                    if message:
                        await inbound(message)
                    if frame.get('needAck') and isinstance(frame.get('seq'), int):
                        await socket.send(json.dumps({'cmd': 'ack', 'seq': frame['seq']}))
            finally:
                self.socket = None
                ping.cancel()
                await asyncio.gather(ping, return_exceptions=True)
