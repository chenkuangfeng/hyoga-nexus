"""平台回调认证与协议解包；认证在挑战、消息解析和成员映射之前完成。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs
import xml.etree.ElementTree as ET

from nexus_platform.errors import Forbidden
from nexus_platform.wecom.crypto import CallbackCrypto, CallbackError
from .feishu import verify_event


def verify_callback(kind: str, config: dict, raw: bytes, headers, query) -> tuple[dict, dict | str | None]:
    """返回认证事件与可选挑战应答；统一错误不暴露正文和密钥。"""
    try:
        if kind in ('feishu', 'lark'):
            event = verify_event(raw, headers, config)
            return event, {'challenge': event['challenge']} if event.get('type') == 'url_verification' else None
        if kind == 'wecom_app':
            timestamp = query.get('timestamp', '')
            if abs(time.time() - int(timestamp)) > 300:
                raise ValueError()
            crypto = CallbackCrypto(config['token'], config['encoding_aes_key'], config['corp_id'])
            encrypted = query.get('echostr') or ET.fromstring(raw).findtext('Encrypt')
            plain = crypto.decrypt(query.get('msg_signature', ''), timestamp, query.get('nonce', ''), encrypted)
            if query.get('echostr'):
                return {}, plain
            event = ET.fromstring(plain)
            if event.findtext('AgentID') != config['corp_agent_id']:
                raise ValueError()
            return {child.tag: child.text or '' for child in event}, None
        if kind == 'slack':
            stamp = headers.get('x-slack-request-timestamp', '')
            if abs(time.time() - int(stamp)) > 300:
                raise ValueError()
            expected = 'v0=' + hmac.new(config['signing_secret'].encode(), b'v0:' + stamp.encode() + b':' + raw, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, headers.get('x-slack-signature', '')):
                raise ValueError()
            event = json.loads(raw)
            return event, {'challenge': event['challenge']} if event.get('type') == 'url_verification' else None
        if kind == 'telegram':
            supplied = headers.get('x-telegram-bot-api-secret-token', '')
            if not config.get('secret_token') or not hmac.compare_digest(config['secret_token'], supplied):
                raise ValueError()
            return json.loads(raw), None
        if kind == 'mattermost':
            if 'application/x-www-form-urlencoded' in headers.get('content-type', ''):
                event = {key: value[0] for key, value in parse_qs(raw.decode()).items()}
            else:
                event = json.loads(raw)
            if not hmac.compare_digest(config['outgoing_token'], str(event.get('token', ''))):
                raise ValueError()
            if event.get('user_id') == config.get('bot_user_id'):
                return {}, None
            return event, None
        if kind == 'yunzhijia':
            event = json.loads(raw)
            fields = ('robotId', 'robotName', 'operatorOpenid', 'operatorName', 'time', 'msgId', 'content')
            body = ','.join(str(event.get(key, '')) for key in fields)
            expected = base64.b64encode(hmac.new(config['secret'].encode(), body.encode(), hashlib.sha1).digest()).decode()
            if not hmac.compare_digest(expected, headers.get('sign', '')):
                raise ValueError()
            # Timestamp units vary by platform client; normalize seconds/milliseconds.
            stamp = int(event['time']); stamp = stamp / 1000 if stamp > 10**11 else stamp
            if abs(time.time() - stamp) > 300:
                raise ValueError()
            return event, None
        raise ValueError()
    except (KeyError, TypeError, AttributeError, ValueError, ET.ParseError, CallbackError):
        raise Forbidden('Invalid IM callback') from None
