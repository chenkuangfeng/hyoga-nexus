"""飞书加密事件验证；正文完整性、时间窗口、应用和 token 同时校验。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

from nexus_platform.errors import Forbidden


def verify_event(raw: bytes, headers, config: dict) -> dict:
    """解密并返回已认证事件；失败统一拒绝，不泄露密钥或正文。"""
    try:
        timestamp, nonce = headers.get('x-lark-request-timestamp', ''), headers.get('x-lark-request-nonce', '')
        if abs(time.time() - int(timestamp)) > 300 or not nonce:
            raise ValueError()
        key = config['encrypt_key']
        expected = hashlib.sha256((timestamp + nonce + key).encode() + raw).hexdigest()
        if not hmac.compare_digest(expected, headers.get('x-lark-signature', '')):
            raise ValueError()
        envelope = json.loads(raw)
        encrypted = base64.b64decode(envelope['encrypt'], validate=True)
        decryptor = Cipher(algorithms.AES(hashlib.sha256(key.encode()).digest()), modes.CBC(encrypted[:16])).decryptor()
        padded = decryptor.update(encrypted[16:]) + decryptor.finalize()
        unpadder = PKCS7(128).unpadder()
        event = json.loads(unpadder.update(padded) + unpadder.finalize())
        header = event.get('header', {})
        token = event.get('token') if event.get('type') == 'url_verification' else header.get('token')
        if not isinstance(token, str) or not hmac.compare_digest(token, config['verification_token']):
            raise ValueError()
        if header and header.get('app_id') != config['app_id']:
            raise ValueError()
        return event
    except (KeyError, TypeError, AttributeError, ValueError):
        raise Forbidden('Invalid IM callback') from None
